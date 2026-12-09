import base64
import unittest

import numpy as np
import onnx
from onnx import TensorProto, helper
import onnxruntime as ort

import modelguard_models as mm
import server


def make_linear_onnx_bytes(weights=(0.55, 0.30, 0.15, 0.002), bias=0.0) -> bytes:
    n_feat = len(weights)
    x_info = helper.make_tensor_value_info("X", TensorProto.FLOAT, [None, n_feat])
    y_info = helper.make_tensor_value_info("Y", TensorProto.FLOAT, [None, 1])
    w_tensor = helper.make_tensor("W", TensorProto.FLOAT, [n_feat, 1], list(weights))
    b_tensor = helper.make_tensor("B", TensorProto.FLOAT, [1], [bias])
    n1 = helper.make_node("MatMul", ["X", "W"], ["XW"])
    n2 = helper.make_node("Add", ["XW", "B"], ["Y"])
    graph = helper.make_graph([n1, n2], "linear_reg", [x_info], [y_info], [w_tensor, b_tensor])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    onnx.checker.check_model(model)
    return model.SerializeToString()


def make_multiclass_tree_onnx_bytes() -> bytes:
    x_info = helper.make_tensor_value_info("X", TensorProto.FLOAT, [None, 2])
    label_info = helper.make_tensor_value_info("label", TensorProto.INT64, [None])
    probs_info = helper.make_tensor_value_info("probabilities", TensorProto.FLOAT, [None, 3])
    tree_node = helper.make_node(
        "TreeEnsembleClassifier",
        ["X"],
        ["label", "probabilities"],
        domain="ai.onnx.ml",
        nodes_treeids=[0, 0, 0],
        nodes_nodeids=[0, 1, 2],
        nodes_featureids=[0, 0, 0],
        nodes_values=[0.5, 0.0, 0.0],
        nodes_hitrates=[1.0, 1.0, 1.0],
        nodes_modes=["BRANCH_LEQ", "LEAF", "LEAF"],
        nodes_truenodeids=[1, 0, 0],
        nodes_falsenodeids=[2, 0, 0],
        nodes_missing_value_tracks_true=[0, 0, 0],
        class_treeids=[0, 0, 0, 0, 0, 0],
        class_nodeids=[1, 1, 1, 2, 2, 2],
        class_ids=[0, 1, 2, 0, 1, 2],
        class_weights=[0.8, 0.1, 0.1, 0.1, 0.2, 0.7],
        classlabels_int64s=[0, 1, 2],
        post_transform="NONE",
    )
    graph = helper.make_graph([tree_node], "tree_clf", [x_info], [label_info, probs_info])
    model = helper.make_model(
        graph,
        opset_imports=[helper.make_opsetid("", 17), helper.make_opsetid("ai.onnx.ml", 1)],
    )
    onnx.checker.check_model(model)
    return model.SerializeToString()


class OnnxAndParityTests(unittest.TestCase):
    def test_onnx_regression_validates_and_matches_original_reference(self):
        raw = make_linear_onnx_bytes()
        spec, sess = mm.validate_onnx_model(
            {
                "format": "modelguard.onnx.v1",
                "name": "test linear onnx",
                "task": "regression",
                "output_name": "next_close",
                "feature_names": ["open", "high", "low", "volume"],
                "example_input": [150.0, 152.0, 148.0, 50.0],
                "onnx_base64": base64.b64encode(raw).decode("ascii"),
            }
        )
        ref_sess = ort.InferenceSession(raw, providers=["CPUExecutionProvider"])
        samples = [
            [150.0, 152.0, 148.0, 50.0],
            [100.0, 104.0, 98.0, 25.0],
            [200.0, 205.0, 195.0, 100.0],
        ]
        rows = []
        for x in samples:
            ref_val = float(ref_sess.run(None, {"X": np.array([x], dtype=np.float32)})[0].reshape(-1)[0])
            rows.append({"features": x, "expected_prediction": ref_val})

        report = mm.run_parity_check(
            spec,
            rows,
            lambda feats: mm.evaluate_uploaded(spec, feats, session=sess),
            rtol=1e-6,
            atol=1e-6,
        )
        self.assertTrue(report["all_passed"])
        self.assertEqual(report["passed_rows"], 3)
        self.assertLessEqual(report["max_abs_diff"], 1e-6)

    def test_onnx_multiclass_tree_preserves_labels_and_probabilities(self):
        raw = make_multiclass_tree_onnx_bytes()
        spec, sess = mm.validate_onnx_model(
            {
                "format": "modelguard.onnx.v1",
                "name": "tree ensemble",
                "task": "multiclass_classification",
                "feature_names": ["f0", "f1"],
                "class_names": ["low", "mid", "high"],
                "onnx_base64": base64.b64encode(raw).decode("ascii"),
            }
        )
        out_low = mm.evaluate_uploaded(spec, [0.2, 0.0], session=sess)
        self.assertEqual(out_low["prediction"], "low")
        self.assertAlmostEqual(out_low["score"], 0.8, places=5)
        self.assertEqual(len(out_low["probabilities"]), 3)

        out_high = mm.evaluate_uploaded(spec, [0.8, 0.0], session=sess)
        self.assertEqual(out_high["prediction"], "high")
        self.assertAlmostEqual(out_high["score"], 0.7, places=5)

    def test_rejects_pickle_zip_and_unsafe_onnx_graphs(self):
        # Pickle payload masquerading as base64 onnx
        with self.assertRaises(ValueError):
            mm.validate_onnx_model(
                {
                    "format": "modelguard.onnx.v1",
                    "task": "regression",
                    "onnx_base64": base64.b64encode(b"\x80\x04\x95fake_pickle").decode("ascii"),
                }
            )
        # ZIP/skops archive masquerading as onnx
        with self.assertRaises(ValueError):
            mm.validate_onnx_model(
                {
                    "format": "modelguard.onnx.v1",
                    "task": "regression",
                    "onnx_base64": base64.b64encode(b"PK\x03\x04fake_zip").decode("ascii"),
                }
            )

        # Custom operator domain rejected
        x_info = helper.make_tensor_value_info("X", TensorProto.FLOAT, [None, 2])
        y_info = helper.make_tensor_value_info("Y", TensorProto.FLOAT, [None, 1])
        custom_node = helper.make_node("CustomOp", ["X"], ["Y"], domain="com.untrusted.op")
        custom_graph = helper.make_graph([custom_node], "bad", [x_info], [y_info])
        custom_model = helper.make_model(
            custom_graph,
            opset_imports=[helper.make_opsetid("", 17), helper.make_opsetid("com.untrusted.op", 1)],
        )
        with self.assertRaises(ValueError):
            mm.validate_onnx_model(
                {
                    "format": "modelguard.onnx.v1",
                    "task": "regression",
                    "onnx_base64": base64.b64encode(custom_model.SerializeToString()).decode("ascii"),
                }
            )

        # External tensor data reference rejected
        ext_tensor = TensorProto(
            name="W",
            data_type=TensorProto.FLOAT,
            dims=[2, 1],
            data_location=TensorProto.EXTERNAL,
        )
        entry = ext_tensor.external_data.add()
        entry.key = "location"
        entry.value = "/etc/passwd"
        mat = helper.make_node("MatMul", ["X", "W"], ["Y"])
        ext_graph = helper.make_graph([mat], "ext", [x_info], [y_info], [ext_tensor])
        ext_model = helper.make_model(ext_graph, opset_imports=[helper.make_opsetid("", 17)])
        with self.assertRaises(ValueError):
            mm.validate_onnx_model(
                {
                    "format": "modelguard.onnx.v1",
                    "task": "regression",
                    "onnx_base64": base64.b64encode(ext_model.SerializeToString()).decode("ascii"),
                }
            )

        # Disallowed Loop control-flow op rejected
        trip_info = helper.make_tensor_value_info("M", TensorProto.INT64, [])
        cond_info = helper.make_tensor_value_info("cond", TensorProto.BOOL, [])
        v_in = helper.make_tensor_value_info("v_in", TensorProto.FLOAT, [None, 2])
        v_out = helper.make_tensor_value_info("v_out", TensorProto.FLOAT, [None, 2])
        body_iter = helper.make_tensor_value_info("iter", TensorProto.INT64, [])
        body_cond_in = helper.make_tensor_value_info("c_in", TensorProto.BOOL, [])
        body_v_in = helper.make_tensor_value_info("b_in", TensorProto.FLOAT, [None, 2])
        body_cond_out = helper.make_tensor_value_info("c_out", TensorProto.BOOL, [])
        body_v_out = helper.make_tensor_value_info("b_out", TensorProto.FLOAT, [None, 2])
        id_c = helper.make_node("Identity", ["c_in"], ["c_out"])
        id_v = helper.make_node("Identity", ["b_in"], ["b_out"])
        body = helper.make_graph([id_c, id_v], "body", [body_iter, body_cond_in, body_v_in], [body_cond_out, body_v_out])
        loop_node = helper.make_node("Loop", ["M", "cond", "v_in"], ["v_out"], body=body)
        trip_const = helper.make_tensor("M", TensorProto.INT64, [], [1])
        cond_const = helper.make_tensor("cond", TensorProto.BOOL, [], [True])
        loop_graph = helper.make_graph([loop_node], "loop_g", [v_in], [v_out], [trip_const, cond_const])
        loop_model = helper.make_model(loop_graph, opset_imports=[helper.make_opsetid("", 17)])
        with self.assertRaises(ValueError):
            mm.validate_onnx_model(
                {
                    "format": "modelguard.onnx.v1",
                    "task": "regression",
                    "onnx_base64": base64.b64encode(loop_model.SerializeToString()).decode("ascii"),
                }
            )

    def test_onnx_neural_mlp_matches_numpy_reference_within_tolerance(self):
        # 2-layer ReLU MLP: y = ReLU(X @ W1 + b1) @ W2 + b2
        w1 = np.array([[0.8, -0.5, 0.2], [0.4, 0.9, -0.7]], dtype=np.float32)
        b1 = np.array([0.1, -0.2, 0.3], dtype=np.float32)
        w2 = np.array([[1.2], [-0.6], [0.5]], dtype=np.float32)
        b2 = np.array([0.25], dtype=np.float32)

        x_info = helper.make_tensor_value_info("X", TensorProto.FLOAT, [None, 2])
        y_info = helper.make_tensor_value_info("Y", TensorProto.FLOAT, [None, 1])
        inits = [
            helper.make_tensor("W1", TensorProto.FLOAT, [2, 3], w1.flatten().tolist()),
            helper.make_tensor("B1", TensorProto.FLOAT, [3], b1.tolist()),
            helper.make_tensor("W2", TensorProto.FLOAT, [3, 1], w2.flatten().tolist()),
            helper.make_tensor("B2", TensorProto.FLOAT, [1], b2.tolist()),
        ]
        nodes = [
            helper.make_node("MatMul", ["X", "W1"], ["Z1"]),
            helper.make_node("Add", ["Z1", "B1"], ["A1"]),
            helper.make_node("Relu", ["A1"], ["H1"]),
            helper.make_node("MatMul", ["H1", "W2"], ["Z2"]),
            helper.make_node("Add", ["Z2", "B2"], ["Y"]),
        ]
        model = helper.make_model(
            helper.make_graph(nodes, "mlp_reg", [x_info], [y_info], inits),
            opset_imports=[helper.make_opsetid("", 17)],
        )
        onnx.checker.check_model(model)
        spec, sess = mm.validate_onnx_model(
            {
                "format": "modelguard.onnx.v1",
                "name": "2-layer ReLU MLP",
                "task": "regression",
                "feature_names": ["x0", "x1"],
                "onnx_base64": base64.b64encode(model.SerializeToString()).decode("ascii"),
            }
        )
        test_inputs = [[0.2, 0.8], [-1.5, 2.0], [3.0, -0.5], [0.0, 0.0]]
        rows = []
        for vec in test_inputs:
            arr = np.array([vec], dtype=np.float32)
            h = np.maximum(0.0, arr @ w1 + b1)
            ref = float((h @ w2 + b2)[0, 0])
            rows.append({"features": vec, "expected_prediction": ref})

        report = mm.run_parity_check(
            spec,
            rows,
            lambda f: mm.evaluate_uploaded(spec, f, session=sess),
            rtol=1e-5,
            atol=1e-5,
        )
        self.assertTrue(report["all_passed"])
        self.assertLessEqual(report["max_abs_diff"], 1e-5)

    def test_rejects_feature_count_and_non_finite_values_on_onnx(self):
        raw = make_linear_onnx_bytes()
        spec, sess = mm.validate_onnx_model(
            {
                "format": "modelguard.onnx.v1",
                "task": "regression",
                "feature_names": ["a", "b", "c", "d"],
                "onnx_base64": base64.b64encode(raw).decode("ascii"),
            }
        )
        with self.assertRaises(ValueError):
            mm.evaluate_uploaded(spec, [1.0, 2.0], session=sess)
        with self.assertRaises(ValueError):
            mm.evaluate_uploaded(spec, [1.0, float("nan"), 3.0, 4.0], session=sess)
        with self.assertRaises(ValueError):
            mm.evaluate_uploaded(spec, [True, 2.0, 3.0, 4.0], session=sess)

    def test_server_validate_model_backwards_compatible_dict_return(self):
        clean = server.validate_model(
            {
                "format": "modelguard.linear.v1",
                "task": "regression",
                "feature_names": ["x"],
                "coefficients": [2.0],
                "intercept": 1.0,
            }
        )
        self.assertIsInstance(clean, dict)
        self.assertEqual(clean["format"], "modelguard.linear.v1")


if __name__ == "__main__":
    unittest.main()
