"""Known geometric examples only; no images, OCR or personal data."""
import unittest

try:
    from desktop.ocr_name_geometry_diagnostic import project_box, coverage_fraction
except ModuleNotFoundError as import_error:
    if import_error.name != "desktop.ocr_name_geometry_diagnostic":
        raise

    def not_implemented(*args, **kwargs):
        raise NotImplementedError("Builder must implement the diagnostic geometry helpers")
    project_box = coverage_fraction = not_implemented


IDENTITY = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]


class NameGeometryDiagnosticTests(unittest.TestCase):
    def assert_points(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        for point, target in zip(actual, expected):
            for value, reference in zip(point, target):
                self.assertAlmostEqual(value, reference)

    def test_identity_projection_and_full_partial_or_missing_coverage(self):
        quad = project_box([10, 20, 30, 40], IDENTITY)
        self.assert_points(quad, [(10, 20), (30, 20), (30, 40), (10, 40)])
        self.assertAlmostEqual(coverage_fraction(quad, [10, 20, 30, 40]), 1.0)
        self.assertAlmostEqual(coverage_fraction(quad, [10, 20, 20, 40]), 0.5)
        self.assertAlmostEqual(coverage_fraction(quad, [40, 50, 60, 70]), 0.0)

    def test_crop_translation_and_resize_use_the_actual_source_coordinates(self):
        # Source x=100..200,y=50..100 becomes x=0..200,y=0..100.
        matrix = [[2, 0, -200], [0, 2, -100], [0, 0, 1]]
        quad = project_box([100, 50, 200, 100], matrix)
        self.assert_points(quad, [(0, 0), (200, 0), (200, 100), (0, 100)])
        self.assertAlmostEqual(coverage_fraction(quad, [0, 0, 100, 100]), 0.5)

    def test_rotated_polygon_coverage_is_not_axis_aligned_bbox_overlap(self):
        matrix = [[1, -1, 10], [1, 1, 0], [0, 0, 1]]
        quad = project_box([0, 0, 10, 10], matrix)
        self.assert_points(quad, [(10, 0), (20, 10), (10, 20), (0, 10)])
        self.assertAlmostEqual(coverage_fraction(quad, [0, 0, 5, 5]), 0.0)
        self.assertAlmostEqual(coverage_fraction(quad, [0, 0, 10, 20]), 0.5)

    def test_perspective_projection_divides_by_the_homogeneous_coordinate(self):
        matrix = [[1, 0, 0], [0, 1, 0], [0.1, 0, 1]]
        quad = project_box([0, 0, 10, 10], matrix)
        self.assert_points(quad, [(0, 0), (5, 0), (5, 5), (0, 10)])
        self.assertAlmostEqual(coverage_fraction(quad, [0, 0, 10, 10]), 1.0)

    def test_undefined_projection_or_zero_area_reference_is_rejected(self):
        with self.assertRaises(ValueError):
            project_box([0, 0, 10, 10], [[1, 0, 0], [0, 1, 0], [0, 0, 0]])
        with self.assertRaises(ValueError):
            coverage_fraction([(0, 0), (0, 0), (0, 0), (0, 0)], [0, 0, 10, 10])


if __name__ == "__main__":
    unittest.main()
