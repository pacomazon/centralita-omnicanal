"""Ficheros de voz compartidos con FreeSWITCH: locuciones de cada cliente y mensajes del contestador.

Estructura (misma ruta en la API y en FreeSWITCH):
    <voz_dir>/<slug>/locuciones/<tipo>.wav     bienvenida, fuera_horario, contestador
    <voz_dir>/<slug>/buzon/<fecha>_<llamante>.wav   los graba FreeSWITCH; la API los pasa a la bandeja
"""

import logging
import os
import re
import struct
import threading
import time
from pathlib import Path

from sqlalchemy import select

from .config import get_settings
from .models import Message, Tenant

log = logging.getLogger(__name__)

PROMPTS = ("bienvenida", "fuera_horario", "contestador")
MAX_PROMPT_BYTES = 8 * 1024 * 1024


def base_dir() -> Path:
    return Path(get_settings().voz_dir)


def _ensure(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    try:  # FreeSWITCH escribe en buzon/ con otro usuario
        os.chmod(path, 0o777)
    except OSError:
        pass
    return path


def tenant_dir(slug: str) -> Path:
    return _ensure(base_dir() / slug)


def prompts_dir(slug: str) -> Path:
    return _ensure(tenant_dir(slug) / "locuciones")


def voicemail_dir(slug: str) -> Path:
    return _ensure(tenant_dir(slug) / "buzon")


def prompt_path(slug: str, kind: str) -> Path:
    return base_dir() / slug / "locuciones" / f"{kind}.wav"


def prompt_if_exists(slug: str, kind: str) -> str | None:
    p = prompt_path(slug, kind)
    return str(p) if p.is_file() else None


def wav_info(data: bytes) -> tuple[int, int, float]:
    """(canales, frecuencia, segundos) de un WAV PCM. ValueError si no lo es."""
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("El fichero no es un WAV")
    pos, fmt, data_len = 12, None, None
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], struct.unpack("<I", data[pos + 4:pos + 8])[0]
        if cid == b"fmt ":
            fmt = struct.unpack("<HHIIHH", data[pos + 8:pos + 24])
        elif cid == b"data":
            data_len = min(size, len(data) - pos - 8)
            break
        pos += 8 + size + (size & 1)
    if fmt is None or data_len is None:
        raise ValueError("WAV incompleto")
    audio_format, channels, rate, byte_rate, _, bits = fmt
    if audio_format != 1 or bits != 16:
        raise ValueError("El WAV debe ser PCM de 16 bits")
    return channels, rate, data_len / byte_rate if byte_rate else 0.0


def save_prompt(slug: str, kind: str, data: bytes) -> float:
    if kind not in PROMPTS:
        raise ValueError("Tipo de locución desconocido")
    if len(data) > MAX_PROMPT_BYTES:
        raise ValueError("La locución es demasiado larga (máximo 8 MB)")
    _, _, seconds = wav_info(data)
    if seconds < 0.5:
        raise ValueError("La locución está vacía")
    target = prompts_dir(slug) / f"{kind}.wav"
    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.chmod(tmp, 0o644)
    tmp.replace(target)
    return seconds


def fmt_seconds(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 60}:{s % 60:02d}"


# --------------------------------------------------------------------------- contestador → bandeja

_VM_NAME = re.compile(r"^(\d{8}-\d{6})_(.{1,40})\.wav$")


def import_voicemails(session_factory) -> int:
    """Pasa a la bandeja los mensajes de voz terminados (sin escribir desde hace unos segundos)."""
    from .inbox import add_message, get_or_create_contact, open_conversation
    from .routers.freeswitch import normalize_number

    root = base_dir()
    if not root.is_dir():
        return 0
    done = 0
    with session_factory() as db:
        for tenant in db.scalars(select(Tenant).where(Tenant.active.is_(True))):
            folder = root / tenant.slug / "buzon"
            if not folder.is_dir():
                continue
            for f in sorted(folder.glob("*.wav")):
                try:
                    if time.time() - f.stat().st_mtime < 6:
                        continue  # todavía grabando
                    ref = f"vm:{tenant.slug}/{f.name}"
                    if db.scalar(select(Message.id).where(Message.external_id == ref)):
                        continue
                    try:
                        seconds = wav_info(f.read_bytes())[2]
                    except ValueError:
                        seconds = 0.0
                    if seconds < 1:  # colgó sin dejar mensaje
                        f.unlink(missing_ok=True)
                        continue
                    m = _VM_NAME.match(f.name)
                    caller = m.group(2) if m else "desconocido"
                    phone = normalize_number(caller) or caller
                    contact = get_or_create_contact(db, tenant.id, phone=phone)
                    conv = open_conversation(db, tenant.id, contact, "voice")
                    msg = add_message(db, conv, "in", f"🎙️ Mensaje de voz ({fmt_seconds(seconds)})", ref)
                    if msg is not None:
                        msg.media = ref
                    db.commit()
                    done += 1
                except Exception:  # un fichero roto no debe parar el resto
                    db.rollback()
                    log.exception("No se pudo importar el mensaje de voz %s", f)
    return done


def voicemail_file(ref: str) -> Path | None:
    if not ref.startswith("vm:"):
        return None
    slug, _, name = ref[3:].partition("/")
    if not _VM_NAME.match(name) or "/" in slug or ".." in slug:
        return None
    p = base_dir() / slug / "buzon" / name
    return p if p.is_file() else None


class VoicemailPoller:
    def __init__(self, session_factory, interval: int):
        self.session_factory = session_factory
        self.interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="voicemail-poller", daemon=True)

    def start(self) -> None:
        if self.interval > 0:
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                import_voicemails(self.session_factory)
            except Exception:
                log.exception("Error revisando el contestador")
