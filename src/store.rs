use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use std::{
    fs,
    io::{Read, Write},
    path::{Path, PathBuf},
};
use uuid::Uuid;
use zeroize::Zeroizing;

#[derive(Default, Clone, Deserialize, Serialize)]
#[serde(default)]
pub struct Profile {
    pub id: String,
    pub name: String,
    pub host: String,
    pub port: u16,
    pub user: String,
    pub key: String,
    pub group: String,
    pub root: String,
    pub auto: bool,
    pub deep: bool,
    pub remember: bool,
    pub(crate) pin: String,
    pub(crate) sealed: Vec<u8>,
}
impl Profile {
    pub fn fresh() -> Self {
        Self {
            id: Uuid::new_v4().to_string(),
            user: "root".into(),
            port: 22,
            remember: true,
            auto: true,
            deep: true,
            root: "/".into(),
            ..Default::default()
        }
    }
    pub fn label(&self) -> String {
        if self.name.is_empty() {
            self.host.clone()
        } else {
            self.name.clone()
        }
    }
    pub fn dest(&self) -> String {
        format!("{}@{}:{}", self.user, self.host, self.port)
    }
    pub fn validate(&self) -> Result<()> {
        ensure!(
            !self.host.is_empty()
                && self.host.len() <= 253
                && !self
                    .host
                    .chars()
                    .any(|c| c.is_control() || c.is_whitespace() || "/\\,@*?".contains(c)),
            "请填写主机地址，不要包含协议或路径"
        );
        ensure!(
            !self.user.is_empty() && self.port > 0,
            "请填写用户名及有效端口"
        );
        ensure!(
            self.root.starts_with('/') && !self.root.split('/').any(|p| p == ".."),
            "分析目录必须是绝对路径"
        );
        Ok(())
    }
    pub fn forget(&mut self) {
        self.pin.clear();
        self.sealed.clear();
    }
    fn scope(&self) -> Vec<u8> {
        serde_json::to_vec(&(
            "XYZ-SSH/Rust/v1",
            &self.id,
            &self.host,
            self.port,
            &self.user,
            &self.pin,
        ))
        .expect("serialize scope")
    }
    pub fn stored(&self) -> bool {
        self.remember && self.key.is_empty() && !self.sealed.is_empty() && !self.pin.is_empty()
    }
    pub fn keep(&mut self, secret: &str, pin: String) -> Result<()> {
        self.forget();
        ensure!(
            self.remember && self.key.is_empty() && !pin.is_empty() && !secret.is_empty(),
            "无法保存登录信息"
        );
        self.pin = pin;
        self.sealed = protect(secret.as_bytes(), &self.scope(), true)?.to_vec();
        Ok(())
    }
    pub fn reuse(&self) -> Result<String> {
        ensure!(self.stored(), "请先输入登录密码");
        let bytes = protect(&self.sealed, &self.scope(), false)?;
        Ok(std::str::from_utf8(&bytes)?.to_owned())
    }
}
// Only the active Windows account can reuse the secret. A different SSH host key must never be tried with it.
fn protect(data: &[u8], entropy: &[u8], seal: bool) -> Result<Zeroizing<Vec<u8>>> {
    use std::ptr::{null, null_mut};
    use windows_sys::Win32::{Foundation::LocalFree, Security::Cryptography::*};
    use zeroize::Zeroize;
    fn blob(data: &[u8]) -> CRYPT_INTEGER_BLOB {
        CRYPT_INTEGER_BLOB {
            cbData: data.len() as u32,
            pbData: data.as_ptr().cast_mut(),
        }
    }
    let mut dst = blob(&[]);
    // DPAPI treats the input blobs as read-only, and allocates an output owned by the caller.
    unsafe {
        let ok = if seal {
            CryptProtectData(
                &blob(data),
                null(),
                &blob(entropy),
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut dst,
            )
        } else {
            CryptUnprotectData(
                &blob(data),
                null_mut(),
                &blob(entropy),
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut dst,
            )
        };
        ensure!(
            ok != 0 && !dst.pbData.is_null(),
            "Windows 未能读取或保存登录信息，请重新输入"
        );
        let bytes = std::slice::from_raw_parts_mut(dst.pbData, dst.cbData as usize);
        let result = Zeroizing::new(bytes.to_vec());
        bytes.zeroize();
        LocalFree(dst.pbData.cast());
        Ok(result)
    }
}
#[derive(Clone, Deserialize, Serialize, Default)]
pub struct Snippet {
    pub category: String,
    pub title: String,
    pub command: String,
}
#[derive(Clone, Deserialize, Serialize)]
#[serde(default)]
pub struct Config {
    pub profiles: Vec<Profile>,
    pub snippets: Vec<Snippet>,
    pub font: u16,
    pub dark: bool,
}
impl Default for Config {
    fn default() -> Self {
        Self {
            profiles: vec![],
            snippets: serde_json::from_str(include_str!("../assets/commands.json"))
                .expect("builtin commands"),
            font: 15,
            dark: false,
        }
    }
}
pub fn home() -> PathBuf {
    std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join("XYZ-SSH-Rust")
}
pub fn archive_dir() -> PathBuf {
    std::env::current_exe()
        .ok()
        .and_then(|e| e.parent().map(Path::to_owned))
        .unwrap_or_else(home)
        .join("分析数据-Rust")
}
pub fn write(path: &Path, data: &[u8]) -> Result<()> {
    let parent = path.parent().context("目标目录无效")?;
    fs::create_dir_all(parent)?;
    let mut file = tempfile::NamedTempFile::new_in(parent)?;
    file.write_all(data)?;
    file.as_file_mut().sync_all()?;
    file.persist(path)?;
    Ok(())
}
fn read_limited(path: &Path, limit: usize) -> Result<Vec<u8>> {
    let mut bytes = Vec::new();
    fs::File::open(path)?
        .take(limit as u64 + 1)
        .read_to_end(&mut bytes)?;
    ensure!(bytes.len() <= limit, "本机设置文件超出读取上限");
    Ok(bytes)
}

impl Config {
    pub fn load() -> Result<Self> {
        Self::load_from(&home())
    }
    fn load_from(folder: &Path) -> Result<Self> {
        let path = folder.join("config.json");
        if !path.try_exists()? {
            return Ok(Self::default());
        }
        let mut cfg: Self = serde_json::from_slice(&read_limited(&path, 16 * 1024 * 1024)?)?;
        cfg.font = cfg.font.clamp(12, 24);
        Ok(cfg)
    }
    pub fn save(&self) -> Result<()> {
        write(
            &home().join("config.json"),
            &serde_json::to_vec_pretty(self)?,
        )
    }
    pub fn upsert(&mut self, p: Profile) {
        if let Some(q) = self.profiles.iter_mut().find(|q| q.id == p.id) {
            *q = p;
        } else {
            self.profiles.push(p)
        }
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn clean() {
        let c = Config::default();
        assert!(c.profiles.is_empty());
        assert_eq!(c.snippets.len(), 64);
    }
    #[test]
    fn clean_upgrade_does_not_import_legacy_profiles_or_archives() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let old = temp.path().join("XYZ-SSH");
        let new = temp.path().join("XYZ-SSH-Rust");
        fs::create_dir(&old)?;
        fs::write(
            old.join("config.json"),
            br#"{"profiles":[{"name":"previous"}],"font":20}"#,
        )?;
        fs::write(old.join("known_hosts"), b"previous")?;
        let clean = Config::load_from(&new)?;
        assert!(clean.profiles.is_empty());
        assert_eq!(clean.font, Config::default().font);
        assert!(!new.exists());
        assert!(archive_dir().ends_with("分析数据-Rust"));
        assert_eq!(fs::read(old.join("known_hosts"))?, b"previous");
        Ok(())
    }
    #[test]
    fn binding() {
        let mut p = Profile::fresh();
        p.host = "example.invalid".into();
        p.remember = true;
        p.keep("test-only-xyz", "test-pin".into()).unwrap();
        assert_eq!(p.reuse().unwrap(), "test-only-xyz");
        assert!(!serde_json::to_string(&p).unwrap().contains("test-only-xyz"));
        p.user = "other".into();
        assert!(p.reuse().is_err());
        p.forget();
        assert!(!p.stored());
    }
}
