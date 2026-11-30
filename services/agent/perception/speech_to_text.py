import logging
import asyncio
import importlib.util
import os
import sys
import tempfile
import wave

logger = logging.getLogger(__name__)


def _is_module_available(name: str) -> bool:
    """Check module availability, supporting frozen PyInstaller and mocked specs in tests."""
    if getattr(sys, "frozen", False):
        try:
            __import__(name)
            return True
        except ImportError:
            return False
    return importlib.util.find_spec(name) is not None


def _load_faster_whisper_model(model_name: str, cpu_threads: int):
    """Import and build faster-whisper inside the worker thread."""
    from faster_whisper import WhisperModel

    return WhisperModel(
        model_name,
        device="cpu",
        compute_type="int8",
        cpu_threads=cpu_threads,
    )


def _load_openai_whisper_model(model_name: str):
    """Import and build openai-whisper inside the worker thread."""
    import whisper

    return whisper.load_model(model_name)


class SpeechToText:
    @staticmethod
    def check_ffmpeg() -> bool:
        import subprocess
        try:
            result = subprocess.run(['ffmpeg', '-version'], capture_output=True, text=True, check=True)
            version_line = result.stdout.split('\n')[0]
            logger.info(f"FFmpeg found: {version_line}")
            return True
        except (subprocess.CalledProcessError, FileNotFoundError):
            return False

    def __init__(self, provider: str, model: str = 'whisper-1', api_key: str = None):
        self.provider = provider
        self.model = model
        self.api_key = api_key
        self._local_model = None
        self._local_backend = None
        self._model_load_lock = asyncio.Lock()
        
        if self.provider == 'openai' and not self.api_key:
            logger.warning("OpenAI key not available, falling back to whisper_local")
            self.provider = 'whisper_local'
            
        if self.provider == 'whisper_local':
            if _is_module_available('faster_whisper'):
                self._local_backend = 'faster-whisper'
            elif _is_module_available('whisper'):
                self._local_backend = 'openai-whisper'
                logger.warning(
                    "faster-whisper is not installed; using the slower openai-whisper backend."
                )
            else:
                logger.error(
                    "Neither faster-whisper nor openai-whisper is installed; "
                    "local speech recognition is unavailable."
                )
                self.provider = None
            if self._local_backend == 'openai-whisper':
                if not self.check_ffmpeg():
                    # Try to find ffmpeg in common winget install path
                    winget_path = os.path.expandvars(
                        r'%LOCALAPPDATA%\Microsoft\WinGet\Packages'
                    )
                    found_ffmpeg = None
                    if os.path.isdir(winget_path):
                        for entry in os.listdir(winget_path):
                            if 'FFmpeg' in entry or 'ffmpeg' in entry:
                                bin_dir = os.path.join(winget_path, entry)
                                # walk to find ffmpeg.exe
                                for root, dirs, files in os.walk(bin_dir):
                                    if 'ffmpeg.exe' in files:
                                        found_ffmpeg = root
                                        break
                                if found_ffmpeg:
                                    break
                    if found_ffmpeg:
                        # Add to PATH for this process
                        os.environ['PATH'] = found_ffmpeg + os.pathsep + os.environ.get('PATH', '')
                        logger.info(f'Added ffmpeg to PATH from winget: {found_ffmpeg}')
                    
                    if not self.check_ffmpeg():  # retry after PATH update
                        logger.warning(
                            'ffmpeg not found. Voice transcription for non-WAV files is unavailable. '
                            'Install with: winget install Gyan.FFmpeg'
                        )
                        # Do not set self.provider = None so standard WAVs can still be transcribed
                        pass
                
                
        logger.info(f"SpeechToText initialized with provider: {self.provider}")

    async def transcribe(self, audio_bytes: bytes, language: str = None) -> str:
        with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as tmp:
            with wave.open(tmp.name, 'wb') as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(audio_bytes)
            tmp_path = tmp.name

        try:
            return await self.transcribe_file(tmp_path, language=language)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    async def transcribe_pcm16(
        self,
        pcm: bytes,
        sample_rate: int = 16000,
        language: str = None,
        *,
        beam_size: int = 1,
        low_latency: bool = True,
    ) -> str:
        """Transcribe raw 16 kHz mono PCM16 without a temporary WAV file.

        Live Voice already has the audio in memory, so skipping the WAV
        round-trip removes disk I/O and a full encode/decode pass per turn.
        """
        if not pcm:
            return ""
        if self.provider != 'whisper_local':
            raise RuntimeError("Raw PCM transcription requires whisper_local.")
        if sample_rate != 16000:
            raise ValueError("Raw PCM transcription expects 16 kHz audio.")
        model = await self._get_local_model()
        if self._local_backend == 'faster-whisper':
            import numpy as np

            audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
            audio *= 1.0 / 32768.0
            return await asyncio.to_thread(
                self._transcribe_faster_whisper,
                model,
                audio,
                language,
                beam_size=beam_size,
                low_latency=low_latency,
            )
        # The openai-whisper backend expects a file; reuse the WAV path.
        return await self.transcribe(pcm, language=language)

    async def warmup(self) -> None:
        if self.provider == 'whisper_local':
            await self._get_local_model()

    async def _get_local_model(self):
        if self._local_model is not None:
            return self._local_model

        async with self._model_load_lock:
            if self._local_model is None:
                model_name = self.model if self.model != 'whisper-1' else 'base'
                if self._local_backend == 'faster-whisper':
                    cpu_threads = min(8, os.cpu_count() or 4)
                    logger.info(
                        "STT_MODEL_LOAD_STARTED backend=faster-whisper model=%s "
                        "device=cpu compute_type=int8 cpu_threads=%d",
                        model_name,
                        cpu_threads,
                    )
                    self._local_model = await asyncio.to_thread(
                        _load_faster_whisper_model,
                        model_name,
                        cpu_threads,
                    )
                else:
                    logger.info(
                        "STT_MODEL_LOAD_STARTED backend=openai-whisper model=%s",
                        model_name,
                    )
                    self._local_model = await asyncio.to_thread(
                        _load_openai_whisper_model,
                        model_name,
                    )
                logger.info(
                    "STT_MODEL_LOAD_COMPLETED backend=%s model=%s",
                    self._local_backend,
                    model_name,
                )
        return self._local_model

    async def transcribe_file(self, file_path: str, language: str = None) -> str:
        if self.provider == 'openai':
            try:
                from openai import AsyncOpenAI
                client = AsyncOpenAI(api_key=self.api_key)
                with open(file_path, 'rb') as audio_file:
                    transcript = await client.audio.transcriptions.create(
                        model=self.model,
                        file=audio_file
                    )
                return transcript.text
            except Exception as e:
                logger.error(f"OpenAI STT error: {e}")
                raise RuntimeError("OpenAI speech transcription failed") from e
                
        elif self.provider == 'whisper_local':
            try:
                model = await self._get_local_model()
                audio = self._read_pcm_wav(file_path)
                if audio is None:
                    if (
                        self._local_backend != 'faster-whisper'
                        and not self.check_ffmpeg()
                    ):
                        raise RuntimeError(
                            "This audio file is not 16 kHz mono PCM WAV and ffmpeg is unavailable."
                        )
                    audio = file_path
                if self._local_backend == 'faster-whisper':
                    return await asyncio.to_thread(
                        self._transcribe_faster_whisper,
                        model,
                        audio,
                        language,
                    )
                result = await asyncio.to_thread(
                    model.transcribe,
                    audio,
                    **({"language": language} if language else {}),
                )
                return result.get('text', '').strip()
            except Exception as e:
                logger.error(f"Local Whisper STT error: {e}")
                raise RuntimeError("Local Whisper speech transcription failed") from e
                
        elif self.provider == 'system':
            raise RuntimeError(
                "System speech recognition is not implemented; use whisper_local or openai."
            )
        
        raise RuntimeError("No speech-to-text provider is available.")

    @staticmethod
    def _transcribe_faster_whisper(
        model,
        audio,
        language: str = None,
        *,
        beam_size: int = 5,
        low_latency: bool = False,
    ) -> str:
        options = {"beam_size": max(1, int(beam_size))}
        if low_latency:
            options.update(
                {
                    "best_of": 1,
                    "temperature": 0.0,
                    "condition_on_previous_text": False,
                    "without_timestamps": True,
                    "word_timestamps": False,
                    "no_speech_threshold": 0.6,
                    # VAD already segments utterances before transcription.
                    "vad_filter": False,
                }
            )
        if language:
            options["language"] = language
        segments, _ = model.transcribe(audio, **options)
        return " ".join(segment.text.strip() for segment in segments).strip()

    @staticmethod
    def _read_pcm_wav(file_path: str):
        try:
            with wave.open(file_path, 'rb') as audio_file:
                if (
                    audio_file.getcomptype() != 'NONE'
                    or audio_file.getnchannels() != 1
                    or audio_file.getsampwidth() != 2
                    or audio_file.getframerate() != 16000
                ):
                    return None
                frames = audio_file.readframes(audio_file.getnframes())
        except (wave.Error, EOFError):
            return None

        if not frames:
            raise ValueError("WAV audio contains no samples")

        import numpy as np

        return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
