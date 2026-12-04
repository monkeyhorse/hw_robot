import unittest
from scripts.prepare_training_datasets import normalize_row, orient_point, assign_splits


class TrainingDataNormalizationTests(unittest.TestCase):
    def test_all_exif_orientations(self):
        expected = [(.2,.3),(.8,.3),(.8,.7),(.2,.7),(.3,.2),(.7,.2),(.7,.8),(.3,.8)]
        for orientation, point in enumerate(expected,1):
            actual = orient_point(.2,.3,orientation)
            for a,b in zip(actual,point):
                self.assertAlmostEqual(a,b)

    def test_reported_exif8_box(self):
        box, polygon, _ = normalize_row('0 0.1930555556 0.689453125 0.0611111111 0.02734375',8)
        cls,x,y,w,h = map(float,box.split())
        self.assertAlmostEqual(x,.689453125)
        self.assertAlmostEqual(y,1-.1930555556)
        self.assertAlmostEqual(w,.02734375)
        self.assertAlmostEqual(h,.0611111111)
        self.assertFalse(polygon)

    def test_polygon_external_box_and_mixed_rows(self):
        polygon,is_polygon,_ = normalize_row('1 .1 .2 .7 .2 .7 .8 .1 .8')
        self.assertEqual(polygon,'1 0.4000000000 0.5000000000 0.6000000000 0.6000000000')
        self.assertTrue(is_polygon)
        self.assertFalse(normalize_row('0 .5 .5 .2 .2')[1])

    def test_bad_rows_refused(self):
        for line in ['2 .5 .5 .2 .2','0 nan .5 .2 .2','0 .5 .5 0 .2','0 .1 .2 .3']:
            with self.assertRaises(ValueError):
                normalize_row(line)

    def test_clipping(self):
        box,_,clipped=normalize_row('0 .05 .5 .2 .2')
        self.assertTrue(clipped)
        self.assertAlmostEqual(float(box.split()[1]),.075)

    def test_indivisible_groups_and_repeatability(self):
        rows=[{'group_id':str(i//3)} for i in range(30)]
        first=assign_splits(rows)
        self.assertEqual(first,assign_splits(rows))
        self.assertEqual(set(first.values()),{'train','val','test'})
        self.assertEqual(len(first),10)
