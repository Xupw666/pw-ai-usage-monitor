"""Secrets stay in a native OS credential vault, never configuration JSON."""
import sys

class CredentialError(RuntimeError):
    pass

class Vault:
    service = "Pw-Ai Usage Monitor"

    def __init__(self, scope="default"):
        import hashlib
        self.service += ":" + hashlib.sha256(scope.encode()).hexdigest()[:20]

    def backend(self):
        try:
            import keyring
            if sys.platform == "darwin":
                from keyring.backends.macOS import Keyring
            elif sys.platform == "win32":
                from keyring.backends.Windows import WinVaultKeyring as Keyring
            else:
                raise ValueError("当前仅支持Mac钥匙串与Windows凭据库")
            return Keyring()
        except ImportError as exc:
            raise ValueError("系统凭据组件未安装，请使用完整安装包") from exc

    def get(self, key):
        try:
            result = self.backend().get_password(self.service, key)
        except Exception as exc:
            raise CredentialError("无法读取系统凭据，请在本机重新授权") from exc
        if not result:
            raise CredentialError("缺少本机授权：" + key.split(":")[0])
        return result

    def set(self, key, value):
        if not value:
            raise ValueError("凭据不能为空")
        try:
            self.backend().set_password(self.service, key, value)
        except Exception as exc:
            raise CredentialError("无法保存系统凭据，请在本机完成授权") from exc

class MemoryVault:
    """Explicit dependency injection for isolated tests only; CLI never uses it."""
    def __init__(self): self.values = {}
    def get(self, key):
        if key not in self.values: raise ValueError("缺少测试凭据")
        return self.values[key]
    def set(self, key, value): self.values[key] = value
