import asyncio
import base64
import json
import os
import uuid
import wave
from pathlib import Path

import httpx
from dotenv import load_dotenv


class BytePlusTTS:
    _SAMPLE_RATE = 16000

    def __init__(self, **kwargs) -> None:
        load_dotenv(Path(__file__).resolve().parents[2] / ".env")
        self._api_key = os.getenv("BYTEPLUS_API_KEY", "").strip()
        self._url = "https://voice.ap-southeast-1.bytepluses.com/api/v3/tts/unidirectional"
        self._resource_id = "seed-tts-2.0"
        self._timeout = kwargs.get("timeout", 30.0)
        self._client: httpx.AsyncClient | None = None

    async def connect(self) -> None:
        """Prepare the HTTP client. The first request opens the connection."""
        if self._client is not None:
            return
        if not self._api_key:
            raise ValueError("Set BYTEPLUS_API_KEY in .env")

        headers = {
            "X-Api-Key": self._api_key,
            "X-Api-Resource-Id": self._resource_id,
        }
        self._client = httpx.AsyncClient(headers=headers, timeout=self._timeout)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _build_payload(self, text: str, speaker: str) -> dict:
        payload = {
            "user": {"uid": "voicebot"},
            "req_params": {
                "text": text,
                "speaker": speaker,
                "audio_params": {"format": "pcm", "sample_rate": self._SAMPLE_RATE},
            },
        }
        return payload

    async def synthesize(self, text: str, speaker: str) -> bytes:
        """Return mono 16-bit PCM at 16 kHz."""
        if not text.strip() or not speaker.strip():
            raise ValueError("Text and speaker are required")
        if self._client is None:
            raise RuntimeError("Call connect() before synthesizing speech")

        payload = self._build_payload(text, speaker)
        request_id = str(uuid.uuid4())
        headers = {"X-Api-Request-Id": request_id}
        async with self._client.stream("POST", self._url, headers=headers, json=payload) as response:
            response.raise_for_status()
            pcm = await self._receive_audio(response)
        return pcm

    @staticmethod
    async def _receive_audio(response: httpx.Response) -> bytes:
        audio = bytearray()
        async for line in response.aiter_lines():
            if not line.strip():
                continue
            message = json.loads(line)
            code = message.get("code")
            if code == 20000000:
                if not audio or len(audio) % 2:
                    raise RuntimeError("BytePlus TTS returned empty or incomplete PCM")
                pcm = bytes(audio)
                return pcm
            if code != 0:
                detail = message.get("message", "Unknown error")
                raise RuntimeError(f"BytePlus TTS error {code}: {detail}")

            data = message.get("data")
            if data:
                chunk = base64.b64decode(data, validate=True)
                audio.extend(chunk)

        raise RuntimeError("BytePlus TTS stream ended before synthesis completed")

    def save_wav(self, pcm: bytes, audio_file: str | Path) -> None:
        with wave.open(str(audio_file), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(self._SAMPLE_RATE)
            audio.writeframes(pcm)


async def demo_tts(text: str, speaker: str, audio_file: Path) -> None:
    client = BytePlusTTS()
    await client.connect()
    try:
        pcm = await client.synthesize(text, speaker)
        client.save_wav(pcm, audio_file)
    finally:
        await client.close()


def main() -> None:
    project_root = Path(__file__).resolve().parents[2]
    audio_file = project_root / "data/audio/audio_test.wav"
    audio_file.parent.mkdir(parents=True, exist_ok=True)
    text = "你好，欢迎使用语音助手。"
    speaker = "zh_female_vv_uranus_bigtts"
    asyncio.run(demo_tts(text, speaker, audio_file))
    print(audio_file)


if __name__ == "__main__":
    main()
