"""
Al Dhafra Visual Matching Engine (512-Dimensional Embeddings + Cosine Similarity)

Supports two backends with an identical 512-D normalized vector contract:
1. Production CLIP Backend (OpenAI CLIP ViT-B/32 via `open_clip`):
   Enabled when `USE_CLIP_MODEL=true` and `open_clip` + `torch` are installed.
2. Lightweight Multi-Scale Descriptor Fallback (Pillow + NumPy):
   Zero-GPU, <20ms inference, ideal for Streamlit Community Cloud free tier.
   Produces deterministic L2-normalized 512-D vectors combining spatial RGB/HSV
   color histograms, gradient orientation histograms, and luminance statistics.
"""

from __future__ import annotations

import base64
import io
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageFilter

EMBEDDING_DIM = 512


@dataclass
class MatchCandidate:
    product_id: str
    product_name: str
    vendor_id: str
    vendor_name: str
    category: str
    confidence: float  # 0.0 to 1.0


@dataclass
class QualityReport:
    clarity_score: float  # 0.0 to 100.0
    width: int
    height: int
    passed: bool
    reason: str


class VisualMatcher:
    """512-D visual embedding & cosine similarity matcher with optional CLIP backend."""

    def __init__(self, use_clip: Optional[bool] = None) -> None:
        if use_clip is None:
            use_clip = os.getenv("USE_CLIP_MODEL", "false").lower() == "true"
        self.backend_name = "Lightweight 512-D Visual Descriptor (Pillow+NumPy)"
        self._clip_model = None
        self._clip_preprocess = None
        self._torch = None

        if use_clip:
            self._try_load_clip()

    def _try_load_clip(self) -> None:
        try:
            import open_clip  # type: ignore
            import torch  # type: ignore

            model, _, preprocess = open_clip.create_model_and_transforms(
                "ViT-B-32", pretrained="laion2b_s34b_b79k"
            )
            model.eval()
            self._clip_model = model
            self._clip_preprocess = preprocess
            self._torch = torch
            self.backend_name = "OpenAI CLIP ViT-B/32 (512-D)"
        except Exception:
            # Graceful fallback when CLIP/torch is not installed in the deployment tier
            self._clip_model = None
            self.backend_name = "Lightweight 512-D Visual Descriptor (Pillow+NumPy)"

    @staticmethod
    def decode_image(image_bytes: bytes) -> Image.Image:
        img = Image.open(io.BytesIO(image_bytes))
        return img.convert("RGB")

    @staticmethod
    def image_to_base64(img: Image.Image, max_size: Tuple[int, int] = (720, 720)) -> str:
        copy_img = img.copy()
        copy_img.thumbnail(max_size, Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        copy_img.save(buf, format="JPEG", quality=85)
        return base64.b64encode(buf.getvalue()).decode("utf-8")

    @staticmethod
    def base64_to_image(b64_str: str) -> Image.Image:
        raw = base64.b64decode(b64_str)
        return Image.open(io.BytesIO(raw)).convert("RGB")

    def assess_quality(self, img: Image.Image) -> QualityReport:
        """
        Pre-filter photo quality (resolution + edge sharpness proxy) before vendor review.
        """
        width, height = img.size
        gray = np.asarray(img.convert("L").resize((256, 256)), dtype=np.float32)

        # Discrete 2D Laplacian energy as a sharpness/clarity metric
        lap = (
            -4.0 * gray[1:-1, 1:-1]
            + gray[:-2, 1:-1]
            + gray[2:, 1:-1]
            + gray[1:-1, :-2]
            + gray[1:-1, 2:]
        )
        variance = float(np.var(lap))
        # Map variance to 0-100 intuitive clarity score
        clarity_score = float(np.clip((np.log1p(variance) / 8.5) * 100.0, 5.0, 100.0))

        if width < 200 or height < 200:
            return QualityReport(
                clarity_score=round(clarity_score, 1),
                width=width,
                height=height,
                passed=False,
                reason="Image resolution is too low (minimum 200x200 px).",
            )
        if clarity_score < 22.0:
            return QualityReport(
                clarity_score=round(clarity_score, 1),
                width=width,
                height=height,
                passed=False,
                reason="Image appears blurry or lacks sufficient visual detail.",
            )
        return QualityReport(
            clarity_score=round(clarity_score, 1),
            width=width,
            height=height,
            passed=True,
            reason="Passed clarity and resolution checks.",
        )

    def embed_image(self, img: Image.Image) -> List[float]:
        """Generate an L2-normalized 512-dimensional visual embedding."""
        if self._clip_model is not None and self._clip_preprocess is not None and self._torch is not None:
            tensor = self._clip_preprocess(img).unsqueeze(0)
            with self._torch.no_grad():
                feats = self._clip_model.encode_image(tensor)
                feats = feats / feats.norm(dim=-1, keepdim=True)
            vec = feats.squeeze(0).cpu().numpy().astype(np.float32)
            return vec.tolist()

        return self._lightweight_512d_embedding(img)

    @staticmethod
    def _lightweight_512d_embedding(img: Image.Image) -> List[float]:
        """
        Build an exact 512-D L2-normalized visual descriptor:
        - 4 spatial quadrants x 3 RGB channels x 8 bins = 96 dims
        - 4 spatial quadrants x 3 HSV channels x 8 bins = 96 dims
        - Global RGB (3 x 32 bins) = 96 dims
        - Global HSV (3 x 32 bins) = 96 dims
        - Edge orientation & magnitude histogram (4 quadrants x 16 bins) = 64 dims
        - Downsampled 8x8 center-crop luminance signature = 64 dims
        Total = 96 + 96 + 96 + 96 + 64 + 64 = 512 dims.
        """
        resized = img.resize((128, 128), Image.Resampling.BILINEAR)
        rgb_arr = np.asarray(resized, dtype=np.float32) / 255.0
        hsv_arr = np.asarray(resized.convert("HSV"), dtype=np.float32) / 255.0

        features: List[np.ndarray] = []

        # 1 & 2. Spatial quadrant histograms (RGB + HSV)
        quads_rgb = [
            rgb_arr[:64, :64],
            rgb_arr[:64, 64:],
            rgb_arr[64:, :64],
            rgb_arr[64:, 64:],
        ]
        quads_hsv = [
            hsv_arr[:64, :64],
            hsv_arr[:64, 64:],
            hsv_arr[64:, :64],
            hsv_arr[64:, 64:],
        ]
        for q in quads_rgb:
            for c in range(3):
                h, _ = np.histogram(q[:, :, c], bins=8, range=(0.0, 1.0), density=True)
                features.append(h.astype(np.float32))
        for q in quads_hsv:
            for c in range(3):
                h, _ = np.histogram(q[:, :, c], bins=8, range=(0.0, 1.0), density=True)
                features.append(h.astype(np.float32))

        # 3 & 4. Global RGB and HSV histograms
        for c in range(3):
            h, _ = np.histogram(rgb_arr[:, :, c], bins=32, range=(0.0, 1.0), density=True)
            features.append(h.astype(np.float32))
        for c in range(3):
            h, _ = np.histogram(hsv_arr[:, :, c], bins=32, range=(0.0, 1.0), density=True)
            features.append(h.astype(np.float32))

        # 5. Edge orientation histogram across 4 quadrants (64 dims)
        gray = np.asarray(resized.convert("L").filter(ImageFilter.GaussianBlur(radius=0.5)), dtype=np.float32) / 255.0
        gx = np.diff(gray, axis=1, append=gray[:, -1:])
        gy = np.diff(gray, axis=0, append=gray[-1:, :])
        mag = np.hypot(gx, gy)
        ang = (np.arctan2(gy, gx) + np.pi) / (2.0 * np.pi)  # 0..1

        for r0, r1 in ((0, 64), (64, 128)):
            for c0, c1 in ((0, 64), (64, 128)):
                h, _ = np.histogram(
                    ang[r0:r1, c0:c1],
                    bins=16,
                    range=(0.0, 1.0),
                    weights=mag[r0:r1, c0:c1],
                )
                features.append(h.astype(np.float32))

        # 6. Center-crop 8x8 luminance signature (64 dims)
        center_crop = resized.crop((24, 24, 104, 104)).convert("L").resize((8, 8), Image.Resampling.BILINEAR)
        lum = (np.asarray(center_crop, dtype=np.float32) / 255.0).flatten()
        features.append(lum)

        vec = np.concatenate(features)
        assert vec.shape == (EMBEDDING_DIM,), f"Expected {EMBEDDING_DIM}-D vector, got {vec.shape}"

        norm = float(np.linalg.norm(vec))
        if norm > 1e-8:
            vec = vec / norm
        return vec.tolist()

    @staticmethod
    def cosine_similarity(vec_a: List[float], vec_b: List[float]) -> float:
        a = np.asarray(vec_a, dtype=np.float32)
        b = np.asarray(vec_b, dtype=np.float32)
        denom = float(np.linalg.norm(a) * np.linalg.norm(b))
        if denom <= 1e-8:
            return 0.0
        sim = float(np.dot(a, b) / denom)
        return float(np.clip(sim, 0.0, 1.0))

    def match_against_catalog(
        self,
        query_embedding: List[float],
        catalog_products: List[Dict[str, Any]],
        top_k: int = 5,
    ) -> Tuple[List[MatchCandidate], float]:
        """
        Compare a 512-D query embedding against all active products.
        Returns (top_k MatchCandidate list, search_latency_ms).
        """
        t0 = time.perf_counter()
        scored: List[MatchCandidate] = []
        for prod in catalog_products:
            prod_emb = prod.get("embedding_vector")
            if not prod_emb:
                continue
            sim = self.cosine_similarity(query_embedding, prod_emb)
            scored.append(
                MatchCandidate(
                    product_id=prod["id"],
                    product_name=prod["name"],
                    vendor_id=prod["vendor_id"],
                    vendor_name=prod["vendor_name"],
                    category=prod.get("category", "General"),
                    confidence=round(sim, 4),
                )
            )
        scored.sort(key=lambda c: c.confidence, reverse=True)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return scored[:top_k], latency_ms
