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
#include "usart.h"
#include "gpio.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */
#include <math.h>
#include <stdbool.h>
#include <stdio.h>

/* USER CODE END Includes */

/* Private typedef -----------------------------------------------------------*/
/* USER CODE BEGIN PTD */

/* USER CODE END PTD */

/* Private define ------------------------------------------------------------*/
/* USER CODE BEGIN PD */
#define ADC_REPORT_INTERVAL_MS 100U
#define ADC_CONVERSION_TIMEOUT_MS 10U
#define UART_TX_TIMEOUT_MS 20U
#define ADC_MAX_COUNT 4095U
#define ADC_REFERENCE_MV 3300U /* Nominal VDDA. Use the measured value if available. */
#define MQ2_CIRCUIT_MV 5000U  /* Vc, the MQ-2 sensing circuit supply. */
/* Measured pairs at PA0 and at the original, unscaled AO node. */
#define MQ2_CLEAN_AIR_PA0_MV 1100U
#define MQ2_CLEAN_AIR_AO_MV 300U
#define MQ2_THRESHOLD_PA0_MV 1700U
#define MQ2_THRESHOLD_AO_MV 3000U
#define MQ2_CLEAR_PA0_MV 1650U

/* USER CODE END PD */

/* Private macro -------------------------------------------------------------*/
/* USER CODE BEGIN PM */

/* USER CODE END PM */

/* Private variables ---------------------------------------------------------*/

/* USER CODE BEGIN PV */
static bool mq2_threshold_active;

/* USER CODE END PV */

/* Private function prototypes -----------------------------------------------*/
void SystemClock_Config(void);
/* USER CODE BEGIN PFP */

/* USER CODE END PFP */

/* Private user code ---------------------------------------------------------*/
/* USER CODE BEGIN 0 */
static bool EstimateMq2PropanePpm(uint32_t sample, uint32_t pa0_mv, double *ppm)
{
  if (sample >= ADC_MAX_COUNT || pa0_mv < MQ2_CLEAN_AIR_PA0_MV ||
      pa0_mv > MQ2_THRESHOLD_PA0_MV)
  {
    return false;
  }

  /* Interpolate only between the measured voltage pairs. */
  const double ao_mv = MQ2_CLEAN_AIR_AO_MV +
    (double)(pa0_mv - MQ2_CLEAN_AIR_PA0_MV) *
    (MQ2_THRESHOLD_AO_MV - MQ2_CLEAN_AIR_AO_MV) /
    (MQ2_THRESHOLD_PA0_MV - MQ2_CLEAN_AIR_PA0_MV);
  if (ao_mv >= MQ2_CIRCUIT_MV)
  {
    return false;
  }

  /* Same sensing circuit for both readings, so the load resistance cancels. */
  const double rs_over_rl = MQ2_CIRCUIT_MV / ao_mv - 1.0;
  const double r0_over_rl = (double)MQ2_CIRCUIT_MV / MQ2_CLEAN_AIR_AO_MV - 1.0;
  /* Log-log fit of the propane curve in Winsen MQ-2 manual v1.6, Fig. 3.
     Approximate (ppm, Rs/R0): (300, .217), (1000, .093), (5000, .031), (10000, .018). */
  *ppm = 34.524 * pow(rs_over_rl / r0_over_rl, -1.41936);
  return true;
}

/* Percent of the PA0 voltage span from clean air to the module LED threshold. */
static uint32_t Mq2ThresholdPercent(uint32_t pa0_mv)
{
  if (pa0_mv <= MQ2_CLEAN_AIR_PA0_MV)
  {
    return 0U;
  }
  if (pa0_mv >= MQ2_THRESHOLD_PA0_MV)
  {
    return 100U;
  }
  return (pa0_mv - MQ2_CLEAN_AIR_PA0_MV) * 100U /
         (MQ2_THRESHOLD_PA0_MV - MQ2_CLEAN_AIR_PA0_MV);
}

static void SendAdcSample(void)
{
  HAL_StatusTypeDef status = HAL_ADC_Start(&hadc1);
  if (status == HAL_OK)
  {
    status = HAL_ADC_PollForConversion(&hadc1, ADC_CONVERSION_TIMEOUT_MS);
    if (status != HAL_OK)
    {
      (void)HAL_ADC_Stop(&hadc1);
    }
  }
  if (status != HAL_OK)
  {
    static const uint8_t fault_message[] = "MQ2,ADC_FAULT\r\n";
    (void)HAL_UART_Transmit(&huart1, fault_message, sizeof(fault_message) - 1U,
                            UART_TX_TIMEOUT_MS);
    return;
  }

  uint32_t sample = HAL_ADC_GetValue(&hadc1);
  uint32_t pa0_mv = (sample * ADC_REFERENCE_MV + ADC_MAX_COUNT / 2U) / ADC_MAX_COUNT;
  if (pa0_mv >= MQ2_THRESHOLD_PA0_MV)
  {
    mq2_threshold_active = true;
  }
  else if (pa0_mv <= MQ2_CLEAR_PA0_MV)
  {
    mq2_threshold_active = false;
  }

  const char *ppm_field = "NA";
  char ppm_text[11];
  double ppm;
  if (EstimateMq2PropanePpm(sample, pa0_mv, &ppm))
  {
    if (ppm < 300.0)
    {
      ppm_field = "<300";
    }
    else if (ppm <= 10000.0)
    {
      (void)snprintf(ppm_text, sizeof(ppm_text), "%lu", (unsigned long)(ppm + 0.5));
      ppm_field = ppm_text;
    }
  }

  uint32_t threshold_percent = Mq2ThresholdPercent(pa0_mv);
  char message[40];
  int length = snprintf(message, sizeof(message), "MQ2,%s,%lu,%lu,%s\r\n",
                        mq2_threshold_active ? "THRESHOLD" : "MONITORING",
                        (unsigned long)pa0_mv, (unsigned long)threshold_percent, ppm_field);
  if (length > 0 && (size_t)length < sizeof(message))
  {
    (void)HAL_UART_Transmit(&huart1, (const uint8_t *)message, (uint16_t)length,
                            UART_TX_TIMEOUT_MS);
  }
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
  MX_USART1_UART_Init();
  /* USER CODE BEGIN 2 */
  if (HAL_ADCEx_Calibration_Start(&hadc1) != HAL_OK)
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
    SendAdcSample();
    HAL_Delay(ADC_REPORT_INTERVAL_MS);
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
  RCC_PeriphCLKInitTypeDef PeriphClkInit = {0};

  /** Initializes the RCC Oscillators according to the specified parameters
  * in the RCC_OscInitTypeDef structure.
  */
  RCC_OscInitStruct.OscillatorType = RCC_OSCILLATORTYPE_HSE;
  RCC_OscInitStruct.HSEState = RCC_HSE_ON;
  RCC_OscInitStruct.HSEPredivValue = RCC_HSE_PREDIV_DIV1;
  RCC_OscInitStruct.HSIState = RCC_HSI_ON;
  RCC_OscInitStruct.PLL.PLLState = RCC_PLL_ON;
  RCC_OscInitStruct.PLL.PLLSource = RCC_PLLSOURCE_HSE;
  RCC_OscInitStruct.PLL.PLLMUL = RCC_PLL_MUL9;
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

  if (HAL_RCC_ClockConfig(&RCC_ClkInitStruct, FLASH_LATENCY_2) != HAL_OK)
  {
    Error_Handler();
  }
  PeriphClkInit.PeriphClockSelection = RCC_PERIPHCLK_ADC;
  PeriphClkInit.AdcClockSelection = RCC_ADCPCLK2_DIV6;
  if (HAL_RCCEx_PeriphCLKConfig(&PeriphClkInit) != HAL_OK)
  {
    Error_Handler();
  }
}

/* USER CODE BEGIN 4 */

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
