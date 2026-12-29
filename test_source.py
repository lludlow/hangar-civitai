import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from source import parse, download, Issue, clean, fetch, terms


class ImportTests(unittest.TestCase):
    def test_urls(self):
        self.assertEqual(
            parse("https://civitai.com/models/7808/example?modelVersionId=9208"),
            (7808, 9208),
        )
        self.assertEqual(parse("7808"), (7808, None))
        with self.assertRaises(Issue):
            parse("https://example.com/models/7808")
        with self.assertRaises(Issue):
            fetch("https://127.0.0.1/test")

    def test_permissions(self):
        self.assertEqual(
            terms({"name": "a", "allowNoCredit": False, "licenses": ["a"]}),
            {"allowNoCredit": False, "licenses": ["a"]},
        )
        self.assertNotIn(
            "testsecret",
            str(
                clean(
                    {
                        "token": "testsecret",
                        "url": "https://example.com/?token=testsecret",
                    }
                )
            ),
        )

    @patch("source.shutil.disk_usage", return_value=MagicMock(free=2**32))
    def test_resume(self, disk):
        with tempfile.TemporaryDirectory() as folder, patch("source.fetch") as get:
            p = Path(folder) / "file.pt"
            p.with_suffix(".pt.part").write_bytes(b"abc")
            r = get.return_value.__enter__.return_value
            r.status_code = 206
            r.headers = {"Content-Range": "bytes 3-5/6"}
            r.iter_content.return_value = [b"def"]
            sha = hashlib.sha256(b"abcdef").hexdigest()
            f = {"hashes": {"SHA256": sha}, "downloadUrl": "file"}
            self.assertEqual(download(f, p, MagicMock()), sha)
            get.assert_called_once_with("file", {"Range": "bytes=3-"})
            self.assertEqual(p.read_bytes(), b"abcdef")
            download(f, p, MagicMock())
            self.assertEqual(get.call_count, 1)

    @patch("source.shutil.disk_usage", return_value=MagicMock(free=2**32))
    def test_mismatch(self, disk):
        with tempfile.TemporaryDirectory() as folder, patch("source.fetch") as get:
            p = Path(folder) / "bad.pt"
            r = get.return_value.__enter__.return_value
            r.status_code = 200
            r.iter_content.return_value = [b"bad"]
            with self.assertRaises(Issue):
                download(
                    {"hashes": {"SHA256": "0" * 64}, "downloadUrl": "file"},
                    p,
                    MagicMock(),
                )
            self.assertFalse(p.exists())
            self.assertFalse(p.with_suffix(".pt.part").exists())


class RedTests(unittest.TestCase):
    def test_red(self):
        from source import inspect_model, RED

        for host in ("civit.red", "civitai.red", "https://www.civitai.red"):
            with patch(
                "source.data",
                return_value={
                    "name": "Test",
                    "type": "Checkpoint",
                    "modelVersions": [{"id": 12, "name": "v", "files": []}],
                },
            ) as get:
                m = inspect_model(host + "/models/5/name?modelVersionId=12")
                get.assert_called_once_with("models/5", RED)
                self.assertEqual(m["selected"], 12)
        with self.assertRaises(Issue):
            parse("https://civitai.red.invalid/models/5")

    def test_headers(self):
        import json
        from classify import classify

        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "weights.safetensors"
            for keys, folder in [
                (
                    [
                        "model.diffusion_model.input_blocks.0.weight",
                        "first_stage_model.encoder.weight",
                    ],
                    "checkpoints",
                ),
                (["model.diffusion_model.input_blocks.0.weight"], "diffusion_models"),
                (["double_blocks.0.img_attn.qkv.weight"], "diffusion_models"),
                (["lora_unet_abc.lora_down.weight"], "loras"),
                (["text_model.encoder.layers.0.weight"], "text_encoders"),
                (["encoder.conv_in.weight", "decoder.conv_out.weight"], "vae"),
                (
                    ["controlnet_down_blocks.0.weight", "down_blocks.0.weight"],
                    "controlnet",
                ),
            ]:
                header = json.dumps(
                    {k: {"shape": [1], "data_offsets": [0, 1]} for k in keys}
                ).encode()
                p.write_bytes(len(header).to_bytes(8, "little") + header + b"x")
                self.assertEqual(
                    classify("Checkpoint", {"type": "Model"}, p)["comfyFolder"], folder
                )
            p.write_bytes(b"x" * 64)
            self.assertEqual(
                classify("LORA", {"type": "Model"}, p)["evidence"], "Civitai metadata"
            )
            self.assertEqual(
                classify("Checkpoint", {"type": "VAE"}, p)["comfyFolder"], "vae"
            )
            self.assertIsNone(classify("Other", {"type": "Model"}, p)["comfyFolder"])
