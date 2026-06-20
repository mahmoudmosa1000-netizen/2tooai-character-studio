# ============================================================
#  apps/ai-worker/pipelines/video_gen.py
#  Videogenerierung — Wan 2.2 / LTX Video / CogVideoX
# ============================================================

import os
import uuid
import logging
import subprocess
from pathlib import Path
from PIL import Image
import torch

logger = logging.getLogger("video_gen")

OUTPUT_DIR = os.getenv("OUTPUT_DIR", "./storage/outputs")


class VideoGenerationPipeline:
    """
    Generiert Videos aus einem Startbild und Textprompts.
    Primär: Wan 2.2 — Fallback: LTX Video → CogVideoX
    """

    def __init__(self, model_manager):
        self.mm = model_manager
        self._video_model = os.getenv("VIDEO_MODEL", "wan2.2")

    # ── Hauptmethode ─────────────────────────────────────────

    async def generate(
        self,
        image_path: str,
        prompt: str,
        motion_prompt: str = "",
        camera_prompt: str = "",
        negative_prompt: str = "",
        duration_seconds: int = 5,
        fps: int = 24,
        width: int = 1280,
        height: int = 720,
        seed: int | None = None,
    ) -> dict:

        full_prompt = self._build_video_prompt(prompt, motion_prompt, camera_prompt)
        logger.info(f"🎬 Generiere Video ({duration_seconds}s @ {fps}fps): {full_prompt[:60]}...")

        source_image = Image.open(image_path).convert("RGB").resize((width, height))
        num_frames = duration_seconds * fps

        # Modell-Auswahl
        if self._video_model == "wan2.2":
            frames = await self._generate_wan(source_image, full_prompt, negative_prompt, num_frames, fps)
        elif self._video_model == "ltx":
            frames = await self._generate_ltx(source_image, full_prompt, negative_prompt, num_frames, fps)
        else:
            frames = await self._generate_cogvideox(full_prompt, num_frames, fps)

        # Frames → MP4 via FFmpeg
        output_path = await self._frames_to_video(frames, fps, seed)
        file_size = os.path.getsize(output_path)

        logger.info(f"✅ Video gespeichert: {output_path} ({file_size/1024/1024:.1f} MB)")
        return {
            "videoPath": output_path,
            "duration": duration_seconds,
            "fps": fps,
            "frames": len(frames),
            "fileSize": file_size,
            "model": self._video_model,
        }

    # ── Wan 2.2 ──────────────────────────────────────────────

    async def _generate_wan(self, image, prompt, negative_prompt, num_frames, fps):
        pipe = self.mm.get_wan()
        if pipe is None:
            raise RuntimeError("Wan 2.2 nicht verfügbar")

        with torch.inference_mode():
            output = pipe(
                image=image,
                prompt=prompt,
                negative_prompt=negative_prompt or "blurry, low quality, distorted",
                num_frames=num_frames,
                num_inference_steps=50,
                guidance_scale=7.5,
            )
        return output.frames[0]  # Liste von PIL-Images

    # ── LTX Video (Fallback) ──────────────────────────────────

    async def _generate_ltx(self, image, prompt, negative_prompt, num_frames, fps):
        try:
            from diffusers import LTXImageToVideoPipeline
            pipe = LTXImageToVideoPipeline.from_pretrained(
                "Lightricks/LTX-Video",
                torch_dtype=torch.bfloat16,
                cache_dir=os.path.join(os.getenv("MODEL_CACHE_DIR", "./storage/models"), "ltx"),
            ).to("cuda")
            with torch.inference_mode():
                output = pipe(
                    image=image, prompt=prompt,
                    negative_prompt=negative_prompt or "",
                    num_frames=num_frames,
                    num_inference_steps=40,
                )
            return output.frames[0]
        except Exception as e:
            logger.error(f"LTX Video Fehler: {e}")
            raise

    # ── CogVideoX (Fallback) ──────────────────────────────────

    async def _generate_cogvideox(self, prompt, num_frames, fps):
        try:
            from diffusers import CogVideoXPipeline
            pipe = CogVideoXPipeline.from_pretrained(
                "THUDM/CogVideoX-5b",
                torch_dtype=torch.bfloat16,
                cache_dir=os.path.join(os.getenv("MODEL_CACHE_DIR", "./storage/models"), "cogvideox"),
            ).to("cuda")
            with torch.inference_mode():
                output = pipe(
                    prompt=prompt,
                    num_frames=num_frames,
                    num_inference_steps=50,
                    guidance_scale=6.0,
                )
            return output.frames[0]
        except Exception as e:
            logger.error(f"CogVideoX Fehler: {e}")
            raise

    # ── FFmpeg: Frames → MP4 ─────────────────────────────────

    async def _frames_to_video(self, frames: list, fps: int, seed=None) -> str:
        import tempfile
        out_folder = Path(OUTPUT_DIR) / "videos"
        out_folder.mkdir(parents=True, exist_ok=True)

        tmp_dir = Path(tempfile.mkdtemp())
        for i, frame in enumerate(frames):
            if not isinstance(frame, Image.Image):
                from PIL import Image as PILImage
                frame = PILImage.fromarray(frame)
            frame.save(tmp_dir / f"frame_{i:05d}.png")

        output_path = out_folder / f"{uuid.uuid4()}.mp4"
        cmd = [
            "ffmpeg", "-y",
            "-framerate", str(fps),
            "-i", str(tmp_dir / "frame_%05d.png"),
            "-c:v", "libx264",
            "-crf", "18",
            "-preset", "slow",
            "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
            str(output_path),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"FFmpeg Fehler: {result.stderr}")

        # Temp-Dateien aufräumen
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return str(output_path)

    # ── Prompt Builder ────────────────────────────────────────

    def _build_video_prompt(self, base: str, motion: str, camera: str) -> str:
        parts = [base]
        if motion: parts.append(motion)
        if camera: parts.append(camera)
        parts.append("smooth motion, cinematic, high quality video")
        return ". ".join(parts)
