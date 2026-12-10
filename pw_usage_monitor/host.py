"""Optional collector on the hub itself, with an independent identity and queue."""
from .core import Store, RECIPIENT
from .secrets import Vault
from .transport import enroll, import_enrollment, configure_mail, peer

def local_collector(store, vault):
    if store.config()["role"] != "hub": raise ValueError("仅汇集主机可以配置本机采集端")
    child = Store(store.root / "local-collector")
    cfg = child.init(store.config()["name"] + " · 本机采集")
    child_vault = Vault(child.get("credential_scope", str(child.root)))
    if not peer(store, cfg["device_id"]):
        registration = enroll(store, vault, cfg["device_id"], RECIPIENT, cfg["name"])
    else:
        registration = {"schema": 1, "hub_id": store.config()["device_id"], "device_id": cfg["device_id"], "recipient": RECIPIENT, "sender": RECIPIENT, "secret": vault.get("peer:" + cfg["device_id"])}
    import_enrollment(child, child_vault, registration)
    if store.get("mail") and not child.get("mail"):
        configure_mail(child, child_vault, store.get("mail"), vault.get("mail:" + store.config()["device_id"]))
    return child, child_vault
