from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://centralita:centralita@postgres:5432/centralita"
    # Clave para la API de administración de la plataforma (alta de clientes, números, agentes).
    admin_api_key: str = "cambiar-esto"
    # Token que Meta envía al verificar el webhook de WhatsApp.
    whatsapp_verify_token: str = "cambiar-esto"
    # App secret de la app de Meta, para validar la firma X-Hub-Signature-256. Vacío = no se valida (solo desarrollo).
    whatsapp_app_secret: str = ""
    whatsapp_graph_url: str = "https://graph.facebook.com/v21.0"
    # Destino SIP por el que FreeSWITCH saca las llamadas hacia Kamailio y, de ahí, al troncal de Netelip.
    outbound_sip_proxy: str = "kamailio:5060"
    # Clave para firmar las sesiones de los agentes en la consola. Vacía = se deriva de ADMIN_API_KEY.
    secret_key: str = ""
    # Horas que dura la sesión de un agente en la consola.
    session_hours: int = 12
    # Cada cuántos segundos se revisan los buzones de correo (0 = desactivado).
    email_poll_seconds: int = 60
    # Conector de WhatsApp por QR (WhatsApp Web). Vacío = desactivado.
    waweb_url: str = ""
    # Secreto compartido entre la API y el conector (cabecera X-Waweb-Secret).
    waweb_secret: str = ""
    # Carpeta compartida con FreeSWITCH: locuciones y mensajes del contestador (misma ruta en ambos).
    voz_dir: str = "/data/voz"
    # Dirección y puerto SIP (perfil de agentes de FreeSWITCH) para configurar teléfonos IP de sobremesa.
    sip_host: str = ""
    sip_port: int = 5070
    # Cada cuántos segundos se buscan mensajes de voz nuevos (0 = desactivado).
    voicemail_poll_seconds: int = 10


@lru_cache
def get_settings() -> Settings:
    return Settings()
