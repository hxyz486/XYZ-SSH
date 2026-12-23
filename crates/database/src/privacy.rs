//! Projection is intentionally shared by every input format.
use regex::Regex;
use std::sync::LazyLock;

static CJK: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new("密[码鑰钥]|口令|令牌|凭据|憑證|私钥|验证码|授权码|认证码|登录码|會話|会话|盐值|密文|密保|助记词|密令|密匙").unwrap()
});
static TABLE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(^|_)(pass(words?|wds?|phrases?)|pwds?|credentials?|secrets?|authentication|authenticators?|cookies?|sessions?|tokens?|keys?|keyrings?|keystores?|keypairs?|vaults?|reset_codes?|recovery_codes?|otp|totp|mfa|oauth|config(urations?)?|settings?|options?|environ(ment)?|env|certificates?|auth_data|login_states?|auth_sessions?|caches?|logins?|headers?|passkeys?|webauthn)($|_)").unwrap()
});
static FIELD: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(^|_)(passwd|passwords?|pass|passcode|passkey|pwd|pwhash|hash|salt|tokens?|cookies?|sessions?|credentials?|pepper|signature|sign|secret|secrets|keys?|pin|pincode|otp|totp|tfa|mfa|jwt|auth|authenticator|authorization|authentication|bearer|tickets?|aes|rsa|sid|csrf|psk|pem|cert|certificate|ssh|md5|sha1|sha256|sha512|digest|nonce|webauthn|mnemonic|captcha|headers?|encrypted|ciphertext|accesscode|passphrase|connection_string|dsn|connection_uri|private_data|recovery_code|remember_me|secret_answer|verification_code|verify_code|reset_code|login_code|security_answer|sms_code|two_factor|backup_code|authcode|access_key|keyfile|api_secret|sshkey|dbpass|pwdhash|userpass|salted|basic_auth|http_authorization)($|_)").unwrap()
});
static FLAT: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new("password|passwd|passhash|passcode|passphrase|passkey|credential|secret|privatekey|idtoken|authtoken|apikey|bearertoken|accesskey|keymaterial|signingkey|encryptionkey|authkey|cookie|sessionid|sessionkey|loginkey|accesstoken|refreshtoken|authcode|verificationcode|securitycode|pinblock|csrftoken|oauthtoken|jwttoken|remembertoken|authdata|keydata|twofactor|totpseed|recoverysalt|passwordsalt|saltvalue|passsalt|authorization|(pwd|token|pwhash)$").unwrap()
});
static FILE_HASH: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^(file|media|content|artifact|blob|image|video|object|attachment|document|evidence)_?(hash|sha_?(1|256|512)|md5|digest|checksum)$").unwrap()
});
static TEXT: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r#"(?i)-----BEGIN [^-]{0,50}(PRIVATE KEY|SECRET KEY|OPENSSH)|\b(bearer|basic)\s+\S{6,}|[a-z]{2,12}://[^/\s@]{1,100}:[^/\s@]+@|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{6,}\.|\$(2[aby]|argon2(id|i|d)|5|6|scrypt|pbkdf2\w*)\$|\b(AKIA[A-Z0-9]{16}|gh[pousr]_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{12,})|(?:password|passwd|passphrase|pw_hash|pwd|secret|token|api[_-]?key|authorization|cookie|session(?:_?id)?|access[_-]?key|private[_-]?key|otp|密码|令牌|私钥)[\s'"]{0,6}[:=]"#).unwrap()
});
static PAIR: LazyLock<Regex> = LazyLock::new(|| Regex::new(r#"([\w.-]+)[\s'"]{0,6}[:=]"#).unwrap());
static OPAQUE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^([0-9A-Fa-f]{32,128}|[A-Za-z0-9/+_-]{60,}={0,2})$").unwrap());

pub(crate) fn normalized(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    let mut lower = false;
    for c in raw.chars() {
        let c = match c {
            '！'..='～' => char::from_u32(c as u32 - 0xfee0).unwrap(),
            other => other,
        };
        if !c.is_alphanumeric() {
            if !out.is_empty() && !out.ends_with('_') {
                out.push('_')
            }
            lower = false;
            continue;
        }
        if lower && c.is_ascii_uppercase() {
            out.push('_')
        }
        out.extend(c.to_lowercase());
        lower = c.is_ascii_lowercase() || c.is_ascii_digit()
    }
    if out.ends_with('_') {
        out.pop();
    }
    out
}
pub fn table(name: &str) -> bool {
    let n = normalized(name);
    let flat = n.replace('_', "");
    n.starts_with("sqlite_")
        || CJK.is_match(&n)
        || n.contains("配置")
        || n.ends_with("config")
        || n.ends_with("settings")
        || TABLE.is_match(&n)
        || FLAT.is_match(&flat)
        || ["sessionstore", "keychain", "sysconfig"]
            .iter()
            .any(|v| flat.contains(v))
}
pub fn column(name: &str) -> bool {
    let n = normalized(name);
    if FILE_HASH.is_match(&n) {
        return false;
    }
    CJK.is_match(&n) || FIELD.is_match(&n) || FLAT.is_match(&n.replace('_', ""))
}
pub fn visible(name: &str, s: String) -> String {
    const HIDDEN: &str = "已遮蔽";
    if s.len() > 65_536 {
        return "长文本 · 超出 64 KiB 显示限制".to_string();
    }
    if s.len() >= 3
        && (TEXT.is_match(&s)
            || (s.contains([':', '=']) && PAIR.captures_iter(&s).any(|p| column(&p[1])))
            || (s.len() >= 32
                && OPAQUE.is_match(s.trim())
                && !(FILE_HASH.is_match(&normalized(name))
                    && s.trim().bytes().all(|b| b.is_ascii_hexdigit()))))
    {
        return HIDDEN.to_string();
    }
    if s.contains(|c: char| {
        (c.is_control() && !matches!(c, '\t' | '\r' | '\n'))
            || matches!(c,'\u{202a}'..='\u{202e}'|'\u{2066}'..='\u{2069}')
    }) {
        return s.replace(
            |c: char| {
                (c.is_control() && !matches!(c, '\t' | '\r' | '\n'))
                    || matches!(c,'\u{202a}'..='\u{202e}'|'\u{2066}'..='\u{2069}')
            },
            "�",
        );
    }
    s
}
