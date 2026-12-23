use super::{Connect, Event, Input, Output, Remote, Worker, notify};
use anyhow::{Context, Result, bail, ensure};
use russh::{
    Channel, ChannelMsg, client,
    keys::{HashAlg, PrivateKeyWithHashAlg, PublicKey, PublicKeyOrCertificate, load_secret_key},
};
use russh_sftp::client::SftpSession;
use std::{
    fs::{self, OpenOptions},
    io::Write,
    path::{Path, PathBuf},
    sync::{Arc, OnceLock},
    time::Duration,
};
use tokio::{net::TcpStream, sync::watch, time::timeout};
use zeroize::Zeroize;

const REQUEST: Duration = Duration::from_secs(16);

struct Verify {
    endpoint: String,
    path: PathBuf,
    pin: Option<String>,
    output: Output,
    trust: watch::Receiver<Option<bool>>,
    stop: watch::Receiver<bool>,
    verified: Arc<OnceLock<String>>,
}

fn canonical_host(host: &str) -> Result<String> {
    let host = host.trim();
    let bare = if host.starts_with('[') || host.ends_with(']') {
        host.strip_prefix('[')
            .and_then(|s| s.strip_suffix(']'))
            .filter(|s| s.contains(':'))
            .context("IPv6 地址括号无效")?
    } else {
        host
    };
    if bare.contains(':') {
        return Ok(bare
            .parse::<std::net::Ipv6Addr>()
            .context("IPv6 地址无效，请单独输入端口")?
            .to_string());
    }
    Ok(bare.to_ascii_lowercase())
}

fn endpoint(host: &str, port: u16) -> Result<String> {
    let host = host.trim().to_ascii_lowercase();
    ensure!(
        !host.is_empty()
            && host.len() <= 255
            && port > 0
            && !host
                .chars()
                .any(|c| c.is_whitespace() || c.is_control() || "[]#|,!*?/@\\".contains(c)),
        "主机地址或端口无效"
    );
    Ok(if port == 22 {
        host
    } else {
        format!("[{host}]:{port}")
    })
}

// Our own per-user OpenSSH-format file. Treat a change of algorithm as a change of identity.
// Never hold the file lock during the UI prompt. Recheck the key under the lock on approval.
fn pin_file(path: &Path, endpoint: &str, key: &PublicKey, approved: bool) -> Result<bool> {
    let parent = path.parent().context("未指定指纹文件")?;
    fs::create_dir_all(parent)?;
    let mut lock = path.as_os_str().to_os_string();
    lock.push(".lock");
    let lock = OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .read(true)
        .open(lock)?;
    lock.try_lock().context("指纹文件正在使用")?;
    let known = match fs::read_to_string(path) {
        Ok(text) => text,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => String::new(),
        Err(e) => return Err(e).context("无法读取指纹文件"),
    };
    let mut matched = false;
    for line in known.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let mut fields = line.split_whitespace();
        let names = fields.next().context("指纹文件格式错误")?;
        ensure!(!names.starts_with(['|', '@']), "此指纹文件含有不支持的条目");
        if !names.split(',').any(|n| n.eq_ignore_ascii_case(endpoint)) {
            continue;
        }
        let alg = fields.next().context("主机公钥类型缺失")?;
        let encoded = fields.next().context("主机公钥缺失")?;
        let saved =
            PublicKey::from_openssh(&format!("{alg} {encoded}")).context("保存的主机公钥无效")?;
        ensure!(
            key.key_data() == saved.key_data(),
            "服务器主机密钥与保存的记录冲突，已停止连接。请核对服务器身份。"
        );
        matched = true;
    }
    if matched || !approved {
        return Ok(matched);
    }
    let mut f = OpenOptions::new().append(true).create(true).open(path)?;
    let sep = if known.is_empty() || known.ends_with('\n') {
        ""
    } else {
        "\n"
    };
    let public = PublicKey::new(key.key_data().clone(), "").to_openssh()?;
    writeln!(f, "{sep}{endpoint} {public}")?;
    f.sync_all()?;
    Ok(true)
}

impl client::Handler for Verify {
    type Error = anyhow::Error;
    async fn check_server_key(&mut self, presented: &PublicKeyOrCertificate) -> Result<bool> {
        ensure!(presented.certificate().is_none(), "当前只支持普通主机公钥");
        let key = presented.public_key();
        let fingerprint = key.fingerprint(HashAlg::Sha256).to_string();
        if let Some(expected) = self.verified.get().or(self.pin.as_ref()) {
            ensure!(
                *expected == fingerprint,
                "服务器指纹已改变，已停止认证。请核对服务器身份。"
            );
        }
        if !pin_file(&self.path, &self.endpoint, &key, false)? {
            self.trust.borrow_and_update();
            notify(
                &self.output,
                Event::HostKey {
                    fingerprint: fingerprint.clone(),
                    algorithm: key.algorithm().to_string(),
                },
            )
            .await?;
            let mut closing = self.stop.clone();
            if *closing.borrow() {
                return Ok(false);
            }
            tokio::select! {
                _=closing.changed()=>return Ok(false),
                change=timeout(Duration::from_secs(100),self.trust.changed())=>{
                    change.context("等待指纹确认超时")??;
                    ensure!(*self.trust.borrow()==Some(true),"未信任服务器，连接已取消");
                }
            }
            pin_file(&self.path, &self.endpoint, &key, true)?;
        }
        let _ = self.verified.set(fingerprint);
        Ok(true)
    }
}

type Ch = Channel<client::Msg>;

async fn accepted(ch: &mut Ch, out: &Output) -> Result<()> {
    loop {
        match ch.wait().await {
            Some(ChannelMsg::Success) => return Ok(()),
            Some(ChannelMsg::Failure) => bail!("服务器拒绝了通道请求"),
            Some(ChannelMsg::Data { data } | ChannelMsg::ExtendedData { data, .. }) => {
                notify(out, Event::Output(data.to_vec())).await?
            }
            Some(ChannelMsg::Close | ChannelMsg::Eof) | None => bail!("服务器已关闭通道"),
            _ => {}
        }
    }
}

async fn start_shell(h: &client::Handle<Verify>, w: &Worker, cols: u16, rows: u16) -> Result<Ch> {
    let mut ch = h.channel_open_session().await?;
    ch.request_pty(
        true,
        "xterm-256color",
        cols.max(1).into(),
        rows.max(1).into(),
        0,
        0,
        &[],
    )
    .await?;
    accepted(&mut ch, &w.output).await?;
    ch.request_shell(true).await?;
    accepted(&mut ch, &w.output).await?;
    Ok(ch)
}

async fn start_sftp(h: &client::Handle<Verify>, tx: &Output) -> Result<()> {
    let ch = h.channel_open_session().await?;
    ch.request_subsystem(false, "sftp").await?;
    let client = SftpSession::new_with_config(
        ch.into_stream(),
        russh_sftp::client::Config {
            request_timeout_secs: 15,
            max_concurrent_reads: 4,
            max_concurrent_writes: 8,
            ..Default::default()
        },
    )
    .await?;
    notify(tx, Event::Remote(Remote::new(client))).await
}

async fn interact(ch: Ch, w: &mut Worker) -> Result<()> {
    let (mut rx, tx) = ch.split();
    let read = async {
        while let Some(msg) = rx.wait().await {
            match msg {
                ChannelMsg::Data { data } | ChannelMsg::ExtendedData { data, .. } => {
                    notify(&w.output, Event::Output(data.to_vec())).await?
                }
                ChannelMsg::Eof | ChannelMsg::Close => break,
                _ => {}
            }
        }
        Ok::<(), anyhow::Error>(())
    };
    let write = async {
        while let Some(msg) = w.input.recv().await {
            match msg {
                Input::Bytes(bytes) => timeout(REQUEST, tx.data_bytes(bytes))
                    .await
                    .context("终端写入超时")??,
                Input::Resize(cols, rows) => {
                    timeout(REQUEST, tx.window_change(cols.into(), rows.into(), 0, 0)).await??
                }
            }
        }
        Ok::<(), anyhow::Error>(())
    };
    tokio::select! {r=read=>r,r=write=>r}
}

pub(super) async fn run(c: Connect, w: Worker, pin: Option<String>) -> Result<()> {
    let host = canonical_host(&c.host)?;
    let label = endpoint(&host, c.port)?;
    ensure!(!c.user.trim().is_empty(), "请指定用户名");
    let stream = timeout(REQUEST, TcpStream::connect((host.as_str(), c.port)))
        .await
        .context("连接服务器超时")?
        .context("无法连接服务器")?;
    stream.set_nodelay(true)?;
    on_stream(c, w, pin, label, stream).await
}

// Release all SSH channels when the owning tab closes, even if a worker retains a Remote.
struct Disconnect(Arc<client::Handle<Verify>>);
impl Drop for Disconnect {
    fn drop(&mut self) {
        let h = self.0.clone();
        tokio::spawn(async move {
            let _ = timeout(
                Duration::from_secs(3),
                h.disconnect(russh::Disconnect::ByApplication, "", ""),
            )
            .await;
        });
    }
}

pub(super) async fn on_stream<
    S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin + Send + 'static,
>(
    mut c: Connect,
    mut w: Worker,
    pin: Option<String>,
    label: String,
    stream: S,
) -> Result<()> {
    let verifier = Verify {
        endpoint: label,
        path: c.known_hosts.clone(),
        pin,
        output: w.output.clone(),
        trust: w.trust.clone(),
        stop: w.stop.clone(),
        verified: w.verified.clone(),
    };
    let config = client::Config {
        keepalive_interval: Some(Duration::from_secs(25)),
        keepalive_max: 3,
        nodelay: true,
        ..Default::default()
    };
    let mut h = timeout(
        Duration::from_secs(120),
        client::connect_stream(Arc::new(config), stream, verifier),
    )
    .await
    .context("SSH 握手超时")??;
    ensure!(w.verified.get().is_some(), "服务器身份未验证");
    let response = timeout(Duration::from_secs(40), async {
        if let Some(path) = &c.key {
            let secret = load_secret_key(
                path,
                (!c.password.is_empty()).then_some(c.password.as_str()),
            )
            .context("无法加载私钥，请核对文件和口令")?;
            let key = PrivateKeyWithHashAlg::new(
                Arc::new(secret),
                h.best_supported_rsa_hash().await?.flatten(),
            );
            Ok::<_, anyhow::Error>(h.authenticate_publickey(c.user.clone(), key).await?)
        } else {
            Ok(
                h.authenticate_password(c.user.clone(), std::mem::take(&mut c.password))
                    .await?,
            )
        }
    })
    .await
    .context("SSH 认证超时")??;
    c.password.zeroize();
    ensure!(response.success(), "SSH 认证未通过，请核对用户名和认证方式");
    let h = Arc::new(h);
    let _disconnect = Disconnect(h.clone());
    let shell = timeout(REQUEST, start_shell(&h, &w, c.cols, c.rows))
        .await
        .context("终端初始化超时")??;
    notify(&w.output, Event::Connected).await?;
    let output = w.output.clone();
    let files = async {
        let result = timeout(REQUEST, start_sftp(&h, &output))
            .await
            .context("SFTP 初始化超时")
            .and_then(|x| x);
        if let Err(e) = result {
            let _ = notify(
                &output,
                Event::Error(format!("SFTP 不可用，终端仍可使用：{e:#}")),
            )
            .await;
        }
    };
    let mut shell = std::pin::pin!(interact(shell, &mut w));
    tokio::select! {r=&mut shell=>r,_=files=>shell.await}
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn literal_ipv6_and_identity() {
        for host in ["::1", "[::1]", "[0:0::1]"] {
            let c = canonical_host(host).unwrap();
            assert_eq!(endpoint(&c, 2222).unwrap(), "[::1]:2222");
            assert_eq!(endpoint(&c, 22).unwrap(), "::1");
        }
        for host in ["[xyz]", "[[::1]]", "localhost:25", "[::1]:22", "::1]"] {
            assert!(canonical_host(host).is_err())
        }
        for host in [
            "host host",
            "host\nname",
            "user@example.org",
            "",
            "/tmp",
            "a,b",
        ] {
            assert!(endpoint(host, 22).is_err())
        }
    }
}
