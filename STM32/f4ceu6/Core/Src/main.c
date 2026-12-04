/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.c
  * @brief          : Main program body
  ******************************************************************************
  * @attention
  *
  * Copyright (c) 2026 STMicroelectronics.
  * All rights reserved.
  *
  * This software is licensed under terms that can be found in the LICENSE file
  * in the root directory of this software component.
  * If no LICENSE file comes with this software, it is provided AS-IS.
  *
  ******************************************************************************
  */
/* USER CODE END Header */
/* Includes ------------------------------------------------------------------*/
#include "main.h"
#include "adc.h"
#include "i2c.h"
#include "gpio.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */
#include <math.h>
#include <stdbool.h>
#include <string.h>

/* USER CODE END Includes */

/* Private typedef -----------------------------------------------------------*/
/* USER CODE BEGIN PTD */

/* USER CODE END PTD */

/* Private define ------------------------------------------------------------*/
/* USER CODE BEGIN PD */
#define ADC_SAMPLE_INTERVAL_MS 1000U
#define ADC_CONVERSION_TIMEOUT_MS 10U
#define ADC_MAX_COUNT 4095U
#define ADC_REFERENCE_MV 3300U /* Nominal VDDA. Use the measured value if available. */
#define ADC_SAMPLE_TIME ADC_SAMPLETIME_480CYCLES

#define GAS_CIRCUIT_MV 5000U
#define GAS_AO_SCALE (2.0 / 3.0)
#define MQ2_ADC_CHANNEL ADC_CHANNEL_3
#define MQ7_ADC_CHANNEL ADC_CHANNEL_4
/* Existing module threshold values; verify against the new wiring. */
#define GAS_THRESHOLD_MV 1700U
#define GAS_CLEAR_MV 1650U
#define TELEMETRY_FRAME_SIZE 21U
#define TELEMETRY_PPM_UNAVAILABLE UINT32_MAX

/* USER CODE END PD */

/* Private macro -------------------------------------------------------------*/
/* USER CODE BEGIN PM */

/* USER CODE END PM */

/* Private variables ---------------------------------------------------------*/

/* USER CODE BEGIN PV */
static bool mq2_threshold_active;
static bool mq7_threshold_active;
static uint8_t telemetry_sequence;
static uint8_t telemetry_published[TELEMETRY_FRAME_SIZE];
static uint8_t telemetry_transmit[TELEMETRY_FRAME_SIZE];
static uint8_t ignored_write;
static volatile bool i2c_recovery_pending;

/* USER CODE END PV */

/* Private function prototypes -----------------------------------------------*/
void SystemClock_Config(void);
/* USER CODE BEGIN PFP */

/* USER CODE END PFP */

/* Private user code ---------------------------------------------------------*/
/* USER CODE BEGIN 0 */
static bool ReadAdcChannel(uint32_t input_channel, uint32_t *sample)
{
  /* ADC1 is configured for software-triggered single conversions. */
  ADC_ChannelConfTypeDef channel = {
    .Channel = input_channel,
    .Rank = 1U,
    .SamplingTime = ADC_SAMPLE_TIME
  };
  if (HAL_ADC_ConfigChannel(&hadc1, &channel) != HAL_OK)
  {
    return false;
  }

  HAL_StatusTypeDef status = HAL_ADC_Start(&hadc1);
  if (status == HAL_OK)
  {
    status = HAL_ADC_PollForConversion(&hadc1, ADC_CONVERSION_TIMEOUT_MS);
    if (status == HAL_OK)
    {
      *sample = HAL_ADC_GetValue(&hadc1);
    }
  }
  HAL_StatusTypeDef stop_status = HAL_ADC_Stop(&hadc1);
  return status == HAL_OK && stop_status == HAL_OK;
}

static uint32_t AdcToMillivolts(uint32_t sample)
{
  return (sample * ADC_REFERENCE_MV + ADC_MAX_COUNT / 2U) / ADC_MAX_COUNT;
}

static uint32_t ReferencePpm(uint32_t sample)
{
  const double ao_mv = (double)sample * ADC_REFERENCE_MV / ADC_MAX_COUNT / GAS_AO_SCALE;
  if (sample >= ADC_MAX_COUNT || ao_mv >= GAS_CIRCUIT_MV)
  {
    return TELEMETRY_PPM_UNAVAILABLE;
  }

  /* Same CSDN fit as the UART implementation. */
  const double r0 = 6.64;
  const double r0_over_rs = r0 * (ao_mv * 0.5) / (GAS_CIRCUIT_MV - ao_mv);
  const double ppm = pow(11.5428 * r0_over_rs, 0.6549);
  if (!isfinite(ppm) || ppm >= 99999.5)
  {
    return TELEMETRY_PPM_UNAVAILABLE;
  }
  return (uint32_t)(ppm + 0.5);
}

static void SampleGasSensor(uint8_t record[8], uint32_t channel, bool *threshold_active)
{
  uint32_t sample;
  uint32_t ppm = TELEMETRY_PPM_UNAVAILABLE;
  uint16_t mv = UINT16_MAX;
  record[0] = 2U; /* ADC fault by default. */
  record[1] = UINT8_MAX;

  if (ReadAdcChannel(channel, &sample) && sample <= ADC_MAX_COUNT)
  {
    mv = (uint16_t)AdcToMillivolts(sample);
    if (mv >= GAS_THRESHOLD_MV)
    {
      *threshold_active = true;
    }
    else if (mv <= GAS_CLEAR_MV)
    {
      *threshold_active = false;
    }

    record[0] = *threshold_active ? 1U : 0U;
    record[1] = (uint8_t)(mv >= GAS_THRESHOLD_MV ? 100U : mv * 100U / GAS_THRESHOLD_MV);
    ppm = ReferencePpm(sample);
  }

  record[2] = (uint8_t)mv;
  record[3] = (uint8_t)(mv >> 8);
  for (uint8_t i = 0U; i < 4U; ++i)
  {
    record[4U + i] = (uint8_t)(ppm >> (8U * i));
  }
}

static uint8_t TelemetryCrc8(const uint8_t *data, size_t length)
{
  uint8_t crc = 0U;
  for (size_t i = 0U; i < length; ++i)
  {
    crc ^= data[i];
    for (uint8_t bit = 0U; bit < 8U; ++bit)
    {
      crc = (uint8_t)(((unsigned int)crc << 1) ^ ((crc & 0x80U) != 0U ? 0x07U : 0U));
    }
  }
  return crc;
}

static void PublishGasSnapshot(void)
{
  uint8_t frame[TELEMETRY_FRAME_SIZE] = {'M', 'Q', 1U, telemetry_sequence++};
  SampleGasSensor(&frame[4], MQ2_ADC_CHANNEL, &mq2_threshold_active);
  SampleGasSensor(&frame[12], MQ7_ADC_CHANNEL, &mq7_threshold_active);
  frame[20] = TelemetryCrc8(frame, 20U);

  /* The address IRQ copies a complete sample pair into its own transmit buffer. */
  uint32_t interrupt_mask = __get_PRIMASK();
  __disable_irq();
  memcpy(telemetry_published, frame, sizeof(frame));
  __set_PRIMASK(interrupt_mask);
}

/* USER CODE END 0 */

/**
  * @brief  The application entry point.
  * @retval int
  */
int main(void)
{

  /* USER CODE BEGIN 1 */

  /* USER CODE END 1 */

  /* MCU Configuration--------------------------------------------------------*/

  /* Reset of all peripherals, Initializes the Flash interface and the Systick. */
  HAL_Init();

  /* USER CODE BEGIN Init */

  /* USER CODE END Init */

  /* Configure the system clock */
  SystemClock_Config();

  /* USER CODE BEGIN SysInit */

  /* USER CODE END SysInit */

  /* Initialize all configured peripherals */
  MX_GPIO_Init();
  MX_ADC1_Init();
  MX_I2C1_Init();
  /* USER CODE BEGIN 2 */
  uint32_t last_sample_at = HAL_GetTick();
  PublishGasSnapshot();
  if (HAL_I2C_EnableListen_IT(&hi2c1) != HAL_OK)
  {
    Error_Handler();
  }

  /* USER CODE END 2 */

  /* Infinite loop */
  /* USER CODE BEGIN WHILE */
  while (1)
  {
    /* USER CODE END WHILE */

    /* USER CODE BEGIN 3 */
    if (i2c_recovery_pending)
    {
      if (HAL_I2C_DeInit(&hi2c1) != HAL_OK)
      {
        Error_Handler();
      }
      __HAL_RCC_I2C1_FORCE_RESET();
      __HAL_RCC_I2C1_RELEASE_RESET();
      HAL_NVIC_ClearPendingIRQ(I2C1_EV_IRQn);
      HAL_NVIC_ClearPendingIRQ(I2C1_ER_IRQn);
      i2c_recovery_pending = false;
      MX_I2C1_Init();
      if (HAL_I2C_EnableListen_IT(&hi2c1) != HAL_OK)
      {
        Error_Handler();
      }
    }

    const uint32_t now = HAL_GetTick();
    if ((uint32_t)(now - last_sample_at) >= ADC_SAMPLE_INTERVAL_MS)
    {
      last_sample_at = now;
      PublishGasSnapshot();
    }
    HAL_Delay(1U);
  }
  /* USER CODE END 3 */
}

/**
  * @brief System Clock Configuration
  * @retval None
  */
void SystemClock_Config(void)
{
  RCC_OscInitTypeDef RCC_OscInitStruct = {0};
  RCC_ClkInitTypeDef RCC_ClkInitStruct = {0};

  /** Configure the main internal regulator output voltage
  */
  __HAL_RCC_PWR_CLK_ENABLE();
  __HAL_PWR_VOLTAGESCALING_CONFIG(PWR_REGULATOR_VOLTAGE_SCALE1);

  /** Initializes the RCC Oscillators according to the specified parameters
  * in the RCC_OscInitTypeDef structure.
  */
  RCC_OscInitStruct.OscillatorType = RCC_OSCILLATORTYPE_HSE;
  RCC_OscInitStruct.HSEState = RCC_HSE_ON;
  RCC_OscInitStruct.PLL.PLLState = RCC_PLL_ON;
  RCC_OscInitStruct.PLL.PLLSource = RCC_PLLSOURCE_HSE;
  RCC_OscInitStruct.PLL.PLLM = 12;
  RCC_OscInitStruct.PLL.PLLN = 96;
  RCC_OscInitStruct.PLL.PLLP = RCC_PLLP_DIV2;
  RCC_OscInitStruct.PLL.PLLQ = 4;
  if (HAL_RCC_OscConfig(&RCC_OscInitStruct) != HAL_OK)
  {
    Error_Handler();
  }

  /** Initializes the CPU, AHB and APB buses clocks
  */
  RCC_ClkInitStruct.ClockType = RCC_CLOCKTYPE_HCLK|RCC_CLOCKTYPE_SYSCLK
                              |RCC_CLOCKTYPE_PCLK1|RCC_CLOCKTYPE_PCLK2;
  RCC_ClkInitStruct.SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK;
  RCC_ClkInitStruct.AHBCLKDivider = RCC_SYSCLK_DIV1;
  RCC_ClkInitStruct.APB1CLKDivider = RCC_HCLK_DIV2;
  RCC_ClkInitStruct.APB2CLKDivider = RCC_HCLK_DIV1;

  if (HAL_RCC_ClockConfig(&RCC_ClkInitStruct, FLASH_LATENCY_3) != HAL_OK)
  {
    Error_Handler();
  }
}

/* USER CODE BEGIN 4 */
void HAL_I2C_AddrCallback(I2C_HandleTypeDef *bus, uint8_t direction, uint16_t address)
{
  (void)address;
  if (bus != &hi2c1)
  {
    return;
  }

  HAL_StatusTypeDef status;
  if (direction == I2C_DIRECTION_RECEIVE)
  {
    memcpy(telemetry_transmit, telemetry_published, sizeof(telemetry_transmit));
    status = HAL_I2C_Slave_Seq_Transmit_IT(bus, telemetry_transmit, sizeof(telemetry_transmit),
                                          I2C_FIRST_AND_LAST_FRAME);
  }
  else
  {
    /* Discard a single unexpected write byte. The protocol uses direct reads. */
    status = HAL_I2C_Slave_Seq_Receive_IT(bus, &ignored_write, 1U, I2C_FIRST_AND_LAST_FRAME);
  }

  if (status != HAL_OK)
  {
    i2c_recovery_pending = true;
  }
}

void HAL_I2C_SlaveRxCpltCallback(I2C_HandleTypeDef *bus)
{
  if (bus == &hi2c1)
  {
    /* Stop accepting additional bytes after the discarded byte. */
    CLEAR_BIT(bus->Instance->CR1, I2C_CR1_ACK);
  }
}

void HAL_I2C_ListenCpltCallback(I2C_HandleTypeDef *bus)
{
  if (bus == &hi2c1 && !i2c_recovery_pending && HAL_I2C_EnableListen_IT(bus) != HAL_OK)
  {
    i2c_recovery_pending = true;
  }
}

void HAL_I2C_ErrorCallback(I2C_HandleTypeDef *bus)
{
  /* HAL returns the bus to listen mode after the controller ends a read with NACK. */
  if (bus == &hi2c1 && (HAL_I2C_GetError(bus) & ~HAL_I2C_ERROR_AF) != 0U)
  {
    i2c_recovery_pending = true;
  }
}

/* USER CODE END 4 */

/**
  * @brief  This function is executed in case of error occurrence.
  * @retval None
  */
void Error_Handler(void)
{
  /* USER CODE BEGIN Error_Handler_Debug */
  /* User can add his own implementation to report the HAL error return state */
  __disable_irq();
  while (1)
  {
  }
  /* USER CODE END Error_Handler_Debug */
}
#ifdef USE_FULL_ASSERT
/**
  * @brief  Reports the name of the source file and the source line number
  *         where the assert_param error has occurred.
  * @param  file: pointer to the source file name
  * @param  line: assert_param error line source number
  * @retval None
  */
void assert_failed(uint8_t *file, uint32_t line)
{
  /* USER CODE BEGIN 6 */
  /* User can add his own implementation to report the file name and line number,
     ex: printf("Wrong parameters value: file %s on line %d\r\n", file, line) */
  /* USER CODE END 6 */
}
#endif /* USE_FULL_ASSERT */
