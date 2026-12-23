"""Local forensic display policy shared by database providers.

Business fields, including contact and account names, are visible. Authentication
material is omitted at projection time. Check text again before constructing IPC.
"""
import re, unicodedata
from functools import lru_cache
from datetime import date,datetime,time
from decimal import Decimal

MAX_CHARS=16*1024
HIDDEN="已遮蔽"
TRUNCATED="…（已截断）"

def _normal(name):
    text=unicodedata.normalize("NFKC",str(name)[:700])
    text=re.sub(r"([a-z0-9])([A-Z])",r"\1_\2",text)
    return re.sub(r"[\W_]+","_",text.lower()).strip("_")

def _has(name,pattern):
    return re.search(r"(?:^|_)(?:"+pattern+r")(?:_|$)",name) is not None

_SENSITIVE_CJK=re.compile("密[码鑰钥]|口令|令牌|凭据|憑證|私钥|验证码|验证码值|授权码|认证码|登录码|會話|会话|盐值|密文|密保|助记词|密令|密匙")
def protected_table(name:str)->bool:
    n=_normal(name)
    if _SENSITIVE_CJK.search(n) or '配置' in n or n.endswith(('config','settings')):return True
    if _has(n,r"pass(?:words?|wds?|phrases?)|pwds?|credentials?|secrets?|authentication|authenticators?|cookies?|sessions?|tokens?|keyrings?|keystores?|keypairs?|private_keys?|api_keys?|keys?|ssh_keys?|vaults?|reset_codes?|recovery_codes?|otp|totp|mfa|oauth|config(?:urations?)?|settings?|options?|environ(?:ment)?|env|certificates?|auth_data|login_states?|auth_sessions?|cache|caches|logins?|headers?|passkeys?|webauthn"):
        return True
    return bool(re.search(r"passwords?|cookiejar|credential|accesstoken|authtoken|sessionstore|secretkey|jwtstore|keychain|privatekey|sysconfig",n.replace('_','')))

@lru_cache(maxsize=4096)
def protected_column(name:str)->bool:
    n=_normal(name)
    flat=n.replace('_','')
    if _SENSITIVE_CJK.search(n):return True
    # Explicit file-integrity fields are useful to cite in a report.
    if _FILE_DIGEST.fullmatch(n):return False
    if _has(n, r"passwd|pass|passcode|passkey|pwd|pwhash|hash|salt|token|tokens|cookie|cookies|session|credential|credentials|pepper|signature|sign|secret|secrets|key|keys|pin|pincode|otp|totp|tfa|mfa|jwt|auth|authenticator|authorization|authentication|bearer|ticket|tickets|aes|rsa|sid|csrf|psk|pem|cert|certificate|ssh|md5|sha1|sha256|sha512|digest|nonce|webauthn|mnemonic|captcha|headers?|encrypted|ciphertext|accesscode|passphrase|connection_string|dsn|connection_uri|private_data|recovery_code|remember_me|secret_answer|verification_code|verify_code|reset_code|login_code|security_answer|sms_code|two_factor|backup_code|authcode|access_key|keyfile|api_secret|sshkey|dbpass|pwdhash|userpass|salted|basic_auth|http_authorization"):
        return True
    return any(t in flat for t in ("password","passwd","passhash","passcode","passphrase","passkey","credential","secret","privatekey","idtoken","authtoken","apikey","bearertoken","accesskey","keymaterial","signingkey","encryptionkey","authkey","cookie","sessionid","sessionkey","loginkey","accesstoken","refreshtoken","authcode","verificationcode","securitycode","pinblock","csrftoken","oauthtoken","jwttoken","remembertoken","authdata","keydata","twofactor","totpseed","recoverysalt","passwordsalt","saltvalue","passsalt","authorization")) or flat.endswith(("pwd","token","pwhash"))

_FILE_DIGEST=re.compile(r'(?:file|media|content|artifact|blob|image|video|object|attachment|document|evidence)_?(?:hash|sha_?(?:1|256|512)|md5|digest|checksum)')
_KEY_VALUE=re.compile(r"""(?<!\w)([\w.-]{1,72})[\s'"]{0,6}[:=]""")
_SECRET_TEXT=re.compile(
    r"-----BEGIN [^-]{0,50}(?:PRIVATE KEY|SECRET KEY|OPENSSH)|"
    r"""(?i:\b(?:bearer|basic)\s+\S{6,}|(?:password|passwd|passphrase|pw_hash|pwd|secret|token|api[_-]?key|authorization|cookie|session(?:_?id)?|access[_-]?key|private[_-]?key|otp|密码|令牌|私钥)[\s'"]{0,6}[:=])|"""
    r"(?i:\b(?:[a-z]{2,12})://[^/\s@]{1,100}:[^/\s@]+@)|"
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{6,}\.|"
    r"\$(?:2[aby]|argon2(?:id|i|d)|5|6|scrypt|pbkdf2\w*)\$|"
    r"\b(?:AKIA[A-Z0-9]{16}|gh[pousr]_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{12,})"
)
_OPAQUE=re.compile(r"(?:[0-9A-Fa-f]{32,128}|[A-Za-z0-9/+_-]{60,}={0,2})\Z")
def visible_value(field:str,raw)->str|None:
    if protected_column(field):return HIDDEN
    if raw is None:return None
    if isinstance(raw,(bytes,memoryview,bytearray)):return f"二进制 · {len(raw):,} 字节"
    if not isinstance(raw,(str,int,float,bool,Decimal,date,datetime,time)):return "复合数据"
    value=str(raw)
    truncated=len(value)>MAX_CHARS
    value=value[:MAX_CHARS]
    if _SECRET_TEXT.search(value) or any(protected_column(m[1]) for m in _KEY_VALUE.finditer(value)):return HIDDEN
    if _OPAQUE.fullmatch(value.strip()) and not (_FILE_DIGEST.fullmatch(_normal(field)) and re.fullmatch(r'[a-fA-F0-9]{32,128}',value)):return HIDDEN
    value=re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069\ud800-\udfff]","�",value)
    return value+(TRUNCATED if truncated else "")
