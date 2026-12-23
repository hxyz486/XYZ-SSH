//! Private in-memory SSH/SFTP peers. Tests never open a network listener.
use super::*;
use russh::{
    Channel, ChannelId, Pty,
    keys::{Algorithm, PrivateKey},
    server::{self, Auth, ChannelOpenHandle, Msg, Session},
};
use russh_sftp::extensions::{self, PosixRenameExtension, StatvfsExtension};
use russh_sftp::protocol::{
    Attrs, Data, ExtendedReply, File, FileAttributes, Handle, Name, OpenFlags, Packet, SftpHandle,
    Status, StatusCode, Version,
};
use std::collections::HashMap;

#[derive(Default)]
struct Ssh {
    channels: HashMap<ChannelId, Channel<Msg>>,
    shell: Option<ChannelId>,
    public_key: Option<russh::keys::PublicKey>,
}
impl server::Handler for Ssh {
    type Error = anyhow::Error;
    async fn auth_password(&mut self, user: &str, password: &str) -> Result<Auth> {
        Ok(
            if self.public_key.is_none() && user == "fixture" && password == "sample" {
                Auth::Accept
            } else {
                Auth::reject()
            },
        )
    }
    async fn auth_publickey(
        &mut self,
        user: &str,
        key: server::VerifiedPublicKey<'_>,
    ) -> Result<Auth> {
        Ok(
            if user == "fixture" && self.public_key.as_ref() == Some(key.public_key) {
                Auth::Accept
            } else {
                Auth::reject()
            },
        )
    }
    async fn channel_open_session(
        &mut self,
        ch: Channel<Msg>,
        reply: ChannelOpenHandle,
        _: &mut Session,
    ) -> Result<()> {
        self.channels.insert(ch.id(), ch);
        reply.accept().await;
        Ok(())
    }
    async fn pty_request(
        &mut self,
        id: ChannelId,
        _: &str,
        _: u32,
        _: u32,
        _: u32,
        _: u32,
        _: &[(Pty, u32)],
        s: &mut Session,
    ) -> Result<()> {
        s.channel_success(id)?;
        Ok(())
    }
    async fn shell_request(&mut self, id: ChannelId, s: &mut Session) -> Result<()> {
        self.shell = Some(id);
        s.channel_success(id)?;
        Ok(())
    }
    async fn window_change_request(
        &mut self,
        id: ChannelId,
        cols: u32,
        rows: u32,
        _: u32,
        _: u32,
        s: &mut Session,
    ) -> Result<()> {
        s.data(id, format!("{cols}x{rows}"))?;
        Ok(())
    }
    async fn data(&mut self, id: ChannelId, data: &[u8], s: &mut Session) -> Result<()> {
        if Some(id) == self.shell {
            s.data(id, data.to_vec())?
        }
        Ok(())
    }
    async fn subsystem_request(
        &mut self,
        id: ChannelId,
        name: &str,
        s: &mut Session,
    ) -> Result<()> {
        assert_eq!(name, "sftp");
        let ch = self.channels.remove(&id).unwrap();
        s.channel_success(id)?;
        russh_sftp::server::run(ch.into_stream(), Fs::new()).await;
        Ok(())
    }
}

struct Fs {
    files: HashMap<String, Vec<u8>>,
    sent: bool,
    extensions: bool,
}
impl Fs {
    fn new() -> Self {
        Self {
            files: HashMap::from([
                ("/a.txt".into(), b"abc".to_vec()),
                ("/proc/mock".into(), b"uptime".to_vec()),
            ]),
            sent: false,
            extensions: false,
        }
    }
    fn attrs(&self, path: &str) -> Result<FileAttributes, StatusCode> {
        let (mode, n) = match path {
            "/link" => (0o120777, 1),
            "/device" => (0o020600, 0),
            "/proc/mock" => (0o100444, 0),
            _ => (
                0o100600,
                self.files.get(path).ok_or(StatusCode::NoSuchFile)?.len() as u64,
            ),
        };
        Ok(FileAttributes {
            permissions: Some(mode),
            size: Some(n),
            uid: Some(1000),
            gid: Some(1000),
            mtime: Some(101),
            atime: Some(100),
            ..Default::default()
        })
    }
}
fn ok(id: u32) -> Result<Status, StatusCode> {
    Ok(Status {
        id,
        status_code: StatusCode::Ok,
        error_message: String::new(),
        language_tag: String::new(),
    })
}
fn label(handle: SftpHandle) -> String {
    String::from_utf8(handle.into_bytes()).unwrap()
}
impl russh_sftp::server::Handler for Fs {
    type Error = StatusCode;
    fn unimplemented(&self) -> StatusCode {
        StatusCode::OpUnsupported
    }
    async fn init(&mut self, _: u32, _: HashMap<String, String>) -> Result<Version, StatusCode> {
        let mut v = Version::new();
        if self.extensions {
            v.extensions.insert(extensions::STATVFS.into(), "2".into());
            v.extensions
                .insert(extensions::POSIX_RENAME.into(), "1".into());
        }
        Ok(v)
    }
    async fn extended(
        &mut self,
        id: u32,
        request: String,
        data: Vec<u8>,
    ) -> Result<Packet, StatusCode> {
        if !self.extensions {
            return Err(StatusCode::OpUnsupported);
        }
        match request.as_str() {
            extensions::STATVFS => {
                let query =
                    russh_sftp::de::from_bytes::<StatvfsExtension>(&mut data.into()).unwrap();
                let blocks = match query.path.as_str() {
                    "/var/lib/vz" => 10_000u64,
                    "/overflow" => u64::MAX,
                    "/zero" => 0,
                    _ => return Err(StatusCode::NoSuchFile),
                };
                // f_bsize != f_frsize, and neither free nor available equals total.
                let fields = [8192u64, 4096, blocks, 30, 10, 200, 100, 80, 3, 0, 255];
                Ok(Packet::ExtendedReply(ExtendedReply {
                    id,
                    data: fields.into_iter().flat_map(u64::to_be_bytes).collect(),
                }))
            }
            extensions::POSIX_RENAME => {
                let op =
                    russh_sftp::de::from_bytes::<PosixRenameExtension>(&mut data.into()).unwrap();
                Ok(Packet::Status(
                    self.rename(id, op.oldpath, op.newpath).await?,
                ))
            }
            _ => Err(StatusCode::OpUnsupported),
        }
    }
    async fn realpath(&mut self, id: u32, _: String) -> Result<Name, StatusCode> {
        Ok(Name {
            id,
            files: vec![File::dummy("/")],
        })
    }
    async fn opendir(&mut self, id: u32, path: String) -> Result<Handle, StatusCode> {
        self.sent = false;
        Ok(Handle {
            id,
            handle: path.into(),
        })
    }
    async fn readdir(&mut self, id: u32, _: SftpHandle) -> Result<Name, StatusCode> {
        if self.sent {
            return Err(StatusCode::Eof);
        }
        self.sent = true;
        let mut files = vec![File::dummy(".."), File::dummy("redirection/other")];
        for name in self.files.keys().filter(|s| !s[1..].contains('/')) {
            files.push(File::new(&name[1..], self.attrs(name)?));
        }
        Ok(Name { id, files })
    }
    async fn lstat(&mut self, id: u32, path: String) -> Result<Attrs, StatusCode> {
        Ok(Attrs {
            id,
            attrs: self.attrs(&path)?,
        })
    }
    async fn stat(&mut self, id: u32, path: String) -> Result<Attrs, StatusCode> {
        self.lstat(id, path).await
    }
    async fn fstat(&mut self, id: u32, h: SftpHandle) -> Result<Attrs, StatusCode> {
        self.lstat(id, label(h)).await
    }
    async fn fsetstat(
        &mut self,
        id: u32,
        _: SftpHandle,
        _: FileAttributes,
    ) -> Result<Status, StatusCode> {
        ok(id)
    }
    async fn open(
        &mut self,
        id: u32,
        path: String,
        flags: OpenFlags,
        _: FileAttributes,
    ) -> Result<Handle, StatusCode> {
        if flags.contains(OpenFlags::CREATE) {
            if !flags.contains(OpenFlags::EXCLUDE) || self.files.contains_key(&path) {
                return Err(StatusCode::Failure);
            }
            self.files.insert(path.clone(), vec![]);
        }
        if !self.files.contains_key(&path) {
            return Err(StatusCode::NoSuchFile);
        }
        Ok(Handle {
            id,
            handle: path.into(),
        })
    }
    async fn close(&mut self, id: u32, _: SftpHandle) -> Result<Status, StatusCode> {
        ok(id)
    }
    async fn read(
        &mut self,
        id: u32,
        h: SftpHandle,
        pos: u64,
        len: u32,
    ) -> Result<Data, StatusCode> {
        let f = &self.files[&label(h)];
        if pos >= f.len() as u64 {
            return Err(StatusCode::Eof);
        }
        Ok(Data {
            id,
            data: f[pos as usize..f.len().min(pos as usize + len as usize)].to_vec(),
        })
    }
    async fn write(
        &mut self,
        id: u32,
        h: SftpHandle,
        pos: u64,
        data: Vec<u8>,
    ) -> Result<Status, StatusCode> {
        let f = self
            .files
            .get_mut(&label(h))
            .ok_or(StatusCode::NoSuchFile)?;
        if pos != f.len() as u64 {
            return Err(StatusCode::Failure);
        }
        f.extend(data);
        ok(id)
    }
    async fn remove(&mut self, id: u32, path: String) -> Result<Status, StatusCode> {
        self.files.remove(&path).ok_or(StatusCode::NoSuchFile)?;
        ok(id)
    }
    async fn rename(&mut self, id: u32, old: String, new: String) -> Result<Status, StatusCode> {
        let data = self.files.remove(&old).ok_or(StatusCode::NoSuchFile)?;
        self.files.insert(new, data);
        ok(id)
    }
}

fn launch(path: &Path, host: PrivateKey, pin: Option<String>) -> (Terminal, Receiver<Event>) {
    launch_fixture(path, host, pin, None)
}

fn launch_fixture(
    path: &Path,
    host: PrivateKey,
    pin: Option<String>,
    public_key: Option<russh::keys::PublicKey>,
) -> (Terminal, Receiver<Event>) {
    let options = Connect {
        host: "fixture.invalid".into(),
        port: 22,
        user: "fixture".into(),
        password: if public_key.is_some() {
            String::new()
        } else {
            "sample".into()
        },
        known_hosts: path.join("known_hosts"),
        key: public_key.as_ref().map(|_| path.join("fixture-openssh")),
        cols: 90,
        rows: 28,
    };
    Terminal::start(move |w| {
        runtime()?.block_on(async {
            let (client, peer) = tokio::io::duplex(128 * 1024);
            let config = server::Config {
                keys: vec![host],
                auth_rejection_time: Duration::ZERO,
                ..Default::default()
            };
            tokio::spawn(async move {
                if let Ok(session) = server::run_stream(
                    Arc::new(config),
                    peer,
                    Ssh {
                        public_key,
                        ..Ssh::default()
                    },
                )
                .await
                {
                    let _ = session.await;
                }
            });
            let mut stop = w.stop.clone();
            tokio::select! {
                _=stop.changed()=>Ok(()),
                r=ssh::on_stream(options,w,pin,"fixture.invalid".into(),client)=>r,
            }
        })
    })
}
fn receive(rx: &Receiver<Event>) -> Event {
    rx.recv_timeout(Duration::from_secs(8))
        .expect("missing event")
}
fn key() -> PrivateKey {
    PrivateKey::random(&mut rand::rng(), Algorithm::Ed25519).unwrap()
}

#[test]
fn authenticates_with_an_ephemeral_openssh_identity() -> Result<()> {
    let temp = tempfile::tempdir()?;
    let identity = key();
    let pem = identity.to_openssh(russh::keys::ssh_key::LineEnding::LF)?;
    std::fs::write(temp.path().join("fixture-openssh"), pem.as_bytes())?;
    let (term, rx) = launch_fixture(
        temp.path(),
        key(),
        None,
        Some(identity.public_key().clone()),
    );
    assert!(matches!(receive(&rx), Event::HostKey { .. }));
    term.confirm(true);
    let event = receive(&rx);
    assert!(matches!(event, Event::Connected), "{event:?}");
    term.close();
    Ok(())
}

#[test]
fn filesystem_capacity_and_atomic_edit() -> Result<()> {
    let session = runtime()?.block_on(async {
        let (client, peer) = tokio::io::duplex(128 * 1024);
        russh_sftp::server::run(
            peer,
            Fs {
                extensions: true,
                ..Fs::new()
            },
        )
        .await;
        russh_sftp::client::SftpSession::new(client).await
    })?;
    let remote = Remote::new(session);
    assert_eq!(remote.capacity("/var/lib/vz")?, 40_960_000);
    for path in ["/zero", "/overflow", "/missing", ""] {
        assert!(remote.capacity(path).is_err());
    }
    remote.save("/a.txt", b"abc", b"new text")?;
    assert_eq!(remote.read("/a.txt", 100)?, b"new text");
    assert_eq!(remote.list("/")?.len(), 1);
    Ok(())
}
use std::path::Path;

#[test]
fn identity_rejection_pinning_and_changed_key() -> Result<()> {
    let d = tempfile::tempdir()?;
    let host = key();
    let (t, r) = launch(d.path(), host.clone(), None);
    assert!(matches!(receive(&r), Event::HostKey { .. }));
    t.confirm(false);
    assert!(matches!(receive(&r), Event::Error(_)));
    assert!(matches!(receive(&r), Event::Closed));
    assert!(!d.path().join("known_hosts").exists());
    let (t, r) = launch(d.path(), host.clone(), None);
    let Event::HostKey { fingerprint, .. } = receive(&r) else {
        panic!("missing fingerprint")
    };
    t.confirm(true);
    assert!(matches!(receive(&r), Event::Connected));
    assert_eq!(t.fingerprint().unwrap(), fingerprint);
    t.close();
    let (t, r) = launch(d.path(), host.clone(), Some(fingerprint));
    assert!(matches!(receive(&r), Event::Connected));
    t.close();
    let (_t, r) = launch(d.path(), host, Some("changed".into()));
    assert!(matches!(receive(&r), Event::Error(_)));
    let (_t, r) = launch(d.path(), key(), None);
    assert!(matches!(receive(&r), Event::Error(_)));
    Ok(())
}

#[test]
fn interactive_terminal_and_file_operations() -> Result<()> {
    let d = tempfile::tempdir()?;
    let (term, rx) = launch(d.path(), key(), None);
    assert!(matches!(receive(&rx), Event::HostKey { .. }));
    term.confirm(true);
    assert!(matches!(receive(&rx), Event::Connected));
    let r = match receive(&rx) {
        Event::Remote(r) => r,
        e => panic!("{e:?}"),
    };
    term.write(b"test");
    assert!(matches!(receive(&rx),Event::Output(o) if o==b"test"));
    term.resize(150, 50);
    assert!(matches!(receive(&rx),Event::Output(o) if o==b"150x50"));
    assert_eq!(r.home()?, "/");
    assert!(
        r.capacity("/var/lib/vz")
            .unwrap_err()
            .to_string()
            .contains("statvfs")
    );
    let entries = r.list("/")?;
    assert_eq!(entries.len(), 1);
    assert_eq!(entries[0].path, "/a.txt");
    assert_eq!(r.read("/a.txt", 2)?, b"ab");
    assert_eq!(r.read_at("/a.txt", 1, 7)?, b"bc");
    assert_eq!(r.read("/proc/mock", 30)?, b"uptime");
    assert!(r.read("/link", 1024).is_err());
    assert!(r.read("/device", 1024).is_err());
    let h = r.hash("/a.txt")?;
    assert_eq!(
        h.sha256,
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    );
    assert_eq!(h.sha1, "a9993e364706816aba3e25717850c26c9cd0d89d");
    assert_eq!(h.md5, "900150983cd24fb0d6963f7d28e17f72");
    let dest = d.path().join("sample");
    r.download("/a.txt", &dest)?;
    assert_eq!(std::fs::read(&dest)?, b"abc");
    assert!(r.download("/a.txt", &dest).is_err());
    assert!(r.upload(&dest, "/a.txt").is_err());
    r.upload(&dest, "/b.txt")?;
    r.rename("/b.txt", "/c.txt")?;
    assert_eq!(r.read("/c.txt", 100)?, b"abc");
    r.delete("/c.txt")?;
    assert!(r.save("/a.txt", b"old", b"new").is_err());
    assert!(r.save("/a.txt", b"abc", b"new").is_err()); // no atomic extension
    assert_eq!(r.read("/a.txt", 100)?, b"abc");
    assert_eq!(r.list("/")?.len(), 1);
    term.close();
    assert!(matches!(receive(&rx), Event::Closed));
    Ok(())
}

#[cfg(windows)]
#[test]
fn windows_console() -> Result<()> {
    let (term, rx) = Terminal::local("cmd.exe", 80, 24);
    let first = receive(&rx);
    assert!(matches!(first, Event::Connected), "{first:?}");
    term.resize(96, 34);
    term.write(b"echo XYZ_PTY_%OS%\r");
    let mut output = vec![];
    while output.len() < 64 * 1024 {
        match receive(&rx) {
            Event::Output(bytes) => output.extend_from_slice(&bytes),
            e => panic!("{e:?}"),
        }
        if String::from_utf8_lossy(&output).contains("XYZ_PTY_Windows_NT") {
            break;
        }
    }
    assert!(String::from_utf8_lossy(&output).contains("XYZ_PTY_Windows_NT"));
    term.close();
    while !matches!(receive(&rx), Event::Closed) {}
    Ok(())
}
