import base64
import binascii
import hmac
import json

from .config import Settings
from .store import Deck

PLAYER_PLUGIN = "asc.{877D99E1-F3A8-4D14-9941-E595C480D086}"


def sign(payload: dict, secret: str) -> str:
    def encode(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    header = encode(b'{"alg":"HS256","typ":"JWT"}')
    content = encode(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode())
    message = f"{header}.{content}"
    signature = hmac.digest(secret.encode(), message.encode("ascii"), "sha256")
    return f"{message}.{encode(signature)}"


def download_authorized(header: str, url: str, secret: str) -> bool:
    scheme, _, token = header.partition(" ")
    if not secret or scheme.lower() != "bearer" or len(token) > 4096:
        return False
    try:
        head, body, signature = token.split(".")
        decoded = base64.urlsafe_b64decode(signature + "===")
        expected = hmac.digest(secret.encode(), f"{head}.{body}".encode("ascii"), "sha256")
        if not hmac.compare_digest(decoded, expected):
            return False
        algorithm = json.loads(base64.urlsafe_b64decode(head + "==="))
        if not isinstance(algorithm, dict) or algorithm.get("alg") != "HS256":
            return False
        payload = json.loads(base64.urlsafe_b64decode(body + "==="))
        return (isinstance(payload, dict) and payload.get("operation") == "download"
                and payload.get("payload") == {"url": url})
    except (ValueError, binascii.Error):
        return False


def playback_source_url(config: Settings, ticket: str) -> str:
    return f"{str(config.onlyoffice_storage_url).rstrip('/')}/internal/office-source/{ticket}"


def player_configuration(deck: Deck, file_version: int, config: Settings, ticket: str | None = None) -> dict:
    server = (f"{config.mindmap_account_origin}/office/{ticket}" if ticket
              else str(config.onlyoffice_public_url).rstrip("/"))
    storage = str(config.onlyoffice_storage_url).rstrip("/")
    plugin = f"{server}/sdkjs-plugins/{PLAYER_PLUGIN[4:]}/config.json"
    payload = {
        "type": "desktop",
        "documentType": "slide",
        "width": "100%",
        "height": "100%",
        "document": {
            "fileType": "pptx",
            "key": ticket or f"mindmap-{deck.id}-{file_version}",
            "title": deck.name,
            "url": playback_source_url(config, ticket) if ticket else f"{storage}/api/documents/{deck.id}",
            "permissions": {"edit": False, "comment": False, "review": False, "print": False, "download": False},
        },
        "editorConfig": {
            "mode": "view",
            "lang": "zh",
            "customization": {"compactHeader": True, "toolbarNoTabs": True, "hideRightMenu": True,
                              "macros": False, "macrosMode": "disable", "chat": False},
            "plugins": {"autostart": [PLAYER_PLUGIN], "pluginsData": [plugin]},
        },
    }
    return {"script_url": f"{server}/web-apps/apps/api/documents/api.js",
            "config": {**payload, "token": sign(payload, config.onlyoffice_jwt_secret.get_secret_value())}}
