import unittest

import server


class SafeModelHandoffTests(unittest.TestCase):
    def setUp(self):
        self.model = server.validate_model({
            "format": "modelguard.linear.v1",
            "name": "unit-test price regressor",
            "task": "regression",
            "output_name": "next_close",
            "feature_names": ["open", "high", "low", "volume"],
            "coefficients": [0.55, 0.30, 0.15, 0.002],
            "intercept": 0,
            "example_input": [150, 152, 148, 50],
        })

    def test_linear_regression_passes_expected_value(self):
        result = server.evaluate_uploaded(self.model, [150, 152, 148, 50])
        self.assertAlmostEqual(result["prediction"], 150.4, places=10)

    def test_standardization_is_applied_before_weights(self):
        model = server.validate_model({
            "format": "modelguard.linear.v1", "task": "regression",
            "feature_names": ["x"], "coefficients": [3], "intercept": 2,
            "feature_means": [10], "feature_scales": [2],
        })
        self.assertEqual(server.evaluate_uploaded(model, [14])["prediction"], 8)

    def test_binary_logistic_model_returns_class_and_probability(self):
        model = server.validate_model({
            "format": "modelguard.linear.v1", "task": "binary_classification",
            "feature_names": ["x"], "coefficients": [2], "intercept": -1,
        })
        result = server.evaluate_uploaded(model, [0.5])
        self.assertEqual(result["prediction"], 1)
        self.assertAlmostEqual(result["score"], 0.5)

    def test_rejects_pickle_and_unknown_formats(self):
        with self.assertRaises(ValueError):
            server.validate_model({"format": "pickle", "payload": "..."})

    def test_rejects_feature_mismatch_and_non_finite_input(self):
        with self.assertRaises(ValueError):
            server.evaluate_uploaded(self.model, [150, 152])
        with self.assertRaises(ValueError):
            server.evaluate_uploaded(self.model, [150, 152, float("nan"), 50])

    def test_rejects_non_finite_coefficients(self):
        with self.assertRaises(ValueError):
            server.validate_model({
                "format": "modelguard.linear.v1", "task": "regression",
                "feature_names": ["x"], "coefficients": [float("inf")],
            })


if __name__ == "__main__":
    unittest.main()
