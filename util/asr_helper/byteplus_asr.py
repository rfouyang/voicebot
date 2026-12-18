import asyncio
import gzip
import json
import os
import uuid
import wave
from pathlib import Path

from dotenv import load_dotenv
from websockets.asyncio.client import ClientConnection, connect as ws_connect
from websockets.protocol import State


class BytePlusASR:
    _SAMPLE_RATE = 16000
    _CHUNK_SECONDS = 0.2
    _CONFIG_HEADER = bytes.fromhex("11 10 11 00")
    _AUDIO_HEADER = bytes.fromhex("11 20 01 00")
    _FINAL_AUDIO_HEADER = bytes.fromhex("11 22 01 00")

    def __init__(self, **kwargs) -> None:
        load_dotenv(Path(__file__).resolve().parents[2] / ".env")

        self._api_key = os.getenv("BYTEPLUS_API_KEY", "")
        self._url = "wss://voice.ap-southeast-1.bytepluses.com/api/v3/sauc/bigmodel_async"
        self._resource_id = "volc.seedasr.sauc.duration"
        self._timeout = kwargs.get('timeout', 30.0)

        self._ws: ClientConnection | None = None
        self._connection_lock = asyncio.Lock()
        self._task_lock = asyncio.Lock()

    async def connect(self) -> None:
        async with self._connection_lock:
            if self._ws is not None and self._ws.state is State.OPEN:
                return
            if not self._api_key.strip():
                raise ValueError("Set BYTEPLUS_API_KEY in .env")
            request_id = str(uuid.uuid4())
            headers = {
                "X-Api-Key": self._api_key,
                "X-Api-Resource-Id": self._resource_id,
                "X-Api-Connect-Id": request_id,
                "X-Api-Request-Id": request_id,
            }
            async with self._task_lock:
                self._ws = await ws_connect(
                    self._url, additional_headers=headers, open_timeout=10, close_timeout=5
                )

    async def close(self) -> None:
        """Interrupt the active transfer before releasing the shared socket."""
        async with self._connection_lock:
            if self._ws is None:
                return
            await self._ws.close()
            async with self._task_lock:
                self._ws = None

    async def transcribe_file(self, audio_file: str | Path) -> str:
        async with self._task_lock:
            if self._ws is None or self._ws.state is not State.OPEN:
                raise RuntimeError("Call connect() before transcribing audio")

            with wave.open(str(audio_file), "rb") as audio:
                self._validate_audio(audio)
                payload = self._build_payload()
                try:
                    text = await self._transcribe(audio, payload)
                except (Exception, asyncio.CancelledError):
                    # An interrupted stream may still have unread responses.
                    await self._ws.close()
                    raise
                return text

    def _validate_audio(self, audio: wave.Wave_read) -> None:
        audio_format = audio.getframerate(), audio.getnchannels(), audio.getsampwidth()
        if audio_format != (self._SAMPLE_RATE, 1, 2):
            raise ValueError("Audio must be a 16 kHz, mono, 16-bit PCM WAV file")
        if not audio.getnframes():
            raise ValueError("Audio file is empty")

    def _build_payload(self) -> dict:
        payload = {
            "user": {"uid": "voicebot"},
            "audio": {"format": "pcm", "rate": self._SAMPLE_RATE, "bits": 16, "channel": 1},
            "request": {"model_name": "bigmodel", "result_type": "full"},
        }
        return payload

    async def _transcribe(self, audio: wave.Wave_read, payload: dict) -> str:
        payload_bytes = json.dumps(payload).encode("utf-8")
        message = self._pack_message(self._CONFIG_HEADER, payload_bytes)
        await self._ws.send(message)

        tasks = [
            asyncio.create_task(self._send_audio(audio)),
            asyncio.create_task(self._receive_result()),
        ]
        try:
            _, text = await asyncio.gather(*tasks)
            return text
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _send_audio(self, audio: wave.Wave_read) -> None:
        frames_per_chunk = int(self._SAMPLE_RATE * self._CHUNK_SECONDS)
        while audio.tell() < audio.getnframes():
            chunk = audio.readframes(frames_per_chunk)
            if not chunk:
                raise ValueError("Truncated WAV audio")
            last = audio.tell() >= audio.getnframes()
            header = self._FINAL_AUDIO_HEADER if last else self._AUDIO_HEADER
            audio_message = self._pack_message(header, chunk)
            await self._ws.send(audio_message)
            if not last:
                await asyncio.sleep(self._CHUNK_SECONDS)

    async def _receive_result(self) -> str:
        text = ""
        while True:
            receive_message = self._ws.recv()
            message = await asyncio.wait_for(receive_message, self._timeout)
            response, is_final = self._parse_response(message)
            result = response.get("result", {})
            if "text" in result:
                text = result["text"]
            if is_final:
                return text

    @staticmethod
    def _pack_message(header: bytes, payload: bytes) -> bytes:
        compressed_payload = gzip.compress(payload)
        payload_size = len(compressed_payload)
        size_bytes = payload_size.to_bytes(4, "big")
        message = header + size_bytes + compressed_payload

        return message

    @staticmethod
    def _parse_response(message: bytes) -> tuple[dict, bool]:
        if not isinstance(message, bytes) or len(message) < 4:
            raise RuntimeError("Invalid BytePlus ASR response header")

        version, header_words = divmod(message[0], 16)
        kind, flags = divmod(message[1], 16)
        compression = message[2] & 0x0F
        if version != 1 or not header_words or kind not in (0x9, 0xF):
            raise RuntimeError("Unsupported BytePlus ASR response header")

        # An error code or optional sequence number occupies one word before the size.
        is_error = kind == 0xF
        offset = header_words * 4
        if is_error or flags & 1:
            offset += 4
        if len(message) < offset + 4:
            raise RuntimeError("Missing BytePlus ASR payload size")

        size = int.from_bytes(message[offset:offset + 4], "big")
        payload = message[offset + 4:]

        if len(payload) != size:
            raise RuntimeError("Truncated BytePlus ASR response payload")

        if compression == 1:
            payload = gzip.decompress(payload)
        elif compression != 0:
            raise RuntimeError("Unsupported BytePlus ASR response compression")

        if is_error:
            code = int.from_bytes(message[offset - 4:offset], "big")
            raise RuntimeError(f"BytePlus ASR error {code}: {payload.decode()}")

        response = json.loads(payload)
        if response.get("code", 0) not in (0, 20000000):
            raise RuntimeError(f"BytePlus ASR error: {response}")

        is_final = bool(flags & 2)

        return response, is_final


async def demo_asr(audio_file: str | Path, *, timeout: float = 30.0) -> str:
    client = BytePlusASR(timeout=timeout)
    await client.connect()
    try:
        text = await client.transcribe_file(audio_file)
        return text
    finally:
        await client.close()


def main() -> None:
    project_root = Path(__file__).resolve().parents[2]
    audio_file = project_root / "data/audio/audio_test.wav"
    text = asyncio.run(demo_asr(audio_file))
    print(text)


if __name__ == "__main__":
    main()
