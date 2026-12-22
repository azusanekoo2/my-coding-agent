import unittest

from calculator import average, median


class AverageTest(unittest.TestCase):
    def test_nonempty_list(self):
        self.assertEqual(average([2, 4, 6]), 4)

    def test_empty_list(self):
        self.assertEqual(average([]), 0)

    def test_floats(self):
        self.assertAlmostEqual(average([1.5, 2.5]), 2.0)

    def test_string_element_raises_type_error(self):
        with self.assertRaises(TypeError):
            average([1, 2, "3"])

    def test_all_string_elements_raise_type_error(self):
        with self.assertRaises(TypeError):
            average(["a", "b"])

    def test_none_element_raises_type_error(self):
        with self.assertRaises(TypeError):
            average([1, None])

    def test_bool_element_raises_type_error(self):
        with self.assertRaises(TypeError):
            average([1, True])


class MedianTest(unittest.TestCase):
    def test_odd_length(self):
        self.assertEqual(median([3, 1, 2]), 2)

    def test_even_length(self):
        self.assertEqual(median([1, 2, 3, 4]), 2.5)

    def test_single_element(self):
        self.assertEqual(median([5]), 5)

    def test_unsorted_input(self):
        self.assertEqual(median([10, -2, 7, 7]), 7)

    def test_floats(self):
        self.assertAlmostEqual(median([1.5, 2.5]), 2.0)

    def test_does_not_mutate_input(self):
        values = [3, 1, 2]
        median(values)
        self.assertEqual(values, [3, 1, 2])

    def test_empty_list_raises_value_error(self):
        with self.assertRaises(ValueError):
            median([])

    def test_string_element_raises_type_error(self):
        with self.assertRaises(TypeError):
            median([1, 2, "3"])

    def test_none_element_raises_type_error(self):
        with self.assertRaises(TypeError):
            median([1, None])

    def test_bool_element_raises_type_error(self):
        with self.assertRaises(TypeError):
            median([1, True])


if __name__ == "__main__":
    unittest.main()
