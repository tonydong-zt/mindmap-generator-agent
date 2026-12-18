import base64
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


def player_configuration(deck: Deck, file_version: int, config: Settings) -> dict:
    server = str(config.onlyoffice_public_url).rstrip("/")
    storage = str(config.onlyoffice_storage_url).rstrip("/")
    plugin = f"{server}/sdkjs-plugins/{PLAYER_PLUGIN[4:]}/config.json"
    payload = {
        "type": "desktop",
        "documentType": "slide",
        "width": "100%",
        "height": "100%",
        "document": {
            "fileType": "pptx",
            "key": f"mindmap-{deck.id}-{file_version}",
            "title": deck.name,
            "url": f"{storage}/api/documents/{deck.id}",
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
