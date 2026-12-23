//! Interactive Windows PTY and SSH/SFTP clients. Only the explicitly selected host is contacted.
//! Terminal methods enqueue requests. Run Remote methods on a background thread.
mod files;
mod keys;
pub use keys::key_bytes;
mod ssh;

use anyhow::{Context, Result, bail};
pub use files::{Digests, Entry, Remote};
use portable_pty::{CommandBuilder, PtySize, native_pty_system};
use std::{
    io::{Read, Write},
    path::PathBuf,
    sync::{
        Arc, OnceLock,
        mpsc::{Receiver, SyncSender, TrySendError, sync_channel},
    },
    thread,
    time::Duration,
};
use tokio::{
    runtime::{Builder, Runtime},
    sync::{mpsc, watch},
};
use zeroize::Zeroize;

pub struct Connect {
    pub host: String,
    pub port: u16,
    pub user: String,
    pub password: String,
    pub key: Option<PathBuf>,
    pub known_hosts: PathBuf,
    pub cols: u16,
    pub rows: u16,
}

impl Drop for Connect {
    fn drop(&mut self) {
        self.password.zeroize();
    }
}

#[derive(Clone, Debug)]
pub enum Event {
    HostKey {
        fingerprint: String,
        algorithm: String,
    },
    Connected,
    Remote(Remote),
    Output(Vec<u8>),
    Error(String),
    Closed,
}

type Output = SyncSender<Event>;

#[derive(Clone)]
pub struct Terminal {
    input: mpsc::UnboundedSender<Input>,
    trust: watch::Sender<Option<bool>>,
    stop: watch::Sender<bool>,
    verified: Arc<OnceLock<String>>,
}

enum Input {
    Bytes(Vec<u8>),
    Resize(u16, u16),
}

struct Worker {
    output: Output,
    input: mpsc::UnboundedReceiver<Input>,
    trust: watch::Receiver<Option<bool>>,
    stop: watch::Receiver<bool>,
    verified: Arc<OnceLock<String>>,
}

fn runtime() -> Result<&'static Runtime> {
    static SHARED: OnceLock<std::io::Result<Runtime>> = OnceLock::new();
    SHARED
        .get_or_init(|| {
            Builder::new_multi_thread()
                .worker_threads(2)
                .thread_name("xyz-io")
                .enable_all()
                .build()
        })
        .as_ref()
        .map_err(|e| anyhow::anyhow!("无法启动网络运行时：{e}"))
}

impl Terminal {
    fn start(run: impl FnOnce(Worker) -> Result<()> + Send + 'static) -> (Self, Receiver<Event>) {
        let (output, events) = sync_channel(192);
        let (input, rx) = mpsc::unbounded_channel();
        let (trust, approved) = watch::channel(None);
        let (stop, closing) = watch::channel(false);
        let verified = Arc::new(OnceLock::new());
        let worker = Worker {
            output: output.clone(),
            input: rx,
            trust: approved,
            stop: closing,
            verified: verified.clone(),
        };
        thread::spawn(move || {
            if let Err(err) = run(worker) {
                let _ = output.send(Event::Error(format!("{err:#}")));
            }
            let _ = output.send(Event::Closed);
        });
        (
            Self {
                input,
                trust,
                stop,
                verified,
            },
            events,
        )
    }

    pub fn ssh(options: Connect) -> (Self, Receiver<Event>) {
        Self::ssh_pinned(options, None)
    }

    /// A retained password must be bound to the previously verified SHA256 host key.
    pub fn ssh_pinned(options: Connect, pin: Option<String>) -> (Self, Receiver<Event>) {
        Self::start(move |worker| {
            let mut stop = worker.stop.clone();
            runtime()?.block_on(async move {
                if *stop.borrow() {
                    return Ok(());
                }
                tokio::select! {
                    biased;
                    _=stop.changed()=>Ok(()),
                    result=ssh::run(options,worker,pin)=>result,
                }
            })
        })
    }

    pub fn local(program: &str, cols: u16, rows: u16) -> (Self, Receiver<Event>) {
        let program = program.to_owned();
        Self::start(move |worker| local(&program, cols, rows, worker))
    }
    pub fn confirm(&self, accept: bool) {
        let _ = self.trust.send(Some(accept));
    }
    pub fn write(&self, bytes: &[u8]) {
        if !bytes.is_empty() {
            let _ = self.input.send(Input::Bytes(bytes.to_owned()));
        }
    }
    pub fn resize(&self, cols: u16, rows: u16) {
        let _ = self.input.send(Input::Resize(cols.max(1), rows.max(1)));
    }
    pub fn close(&self) {
        let _ = self.stop.send(true);
    }
    pub fn fingerprint(&self) -> Option<String> {
        self.verified.get().cloned()
    }
}

async fn notify(tx: &Output, mut event: Event) -> Result<()> {
    loop {
        match tx.try_send(event) {
            Ok(()) => return Ok(()),
            Err(TrySendError::Disconnected(_)) => bail!("终端已关闭"),
            Err(TrySendError::Full(e)) => {
                event = e;
                tokio::time::sleep(Duration::from_millis(8)).await;
            }
        }
    }
}

fn local(program: &str, cols: u16, rows: u16, mut worker: Worker) -> Result<()> {
    let runtime = runtime()?;
    let size = |cols: u16, rows: u16| PtySize {
        cols: cols.max(1),
        rows: rows.max(1),
        pixel_width: 0,
        pixel_height: 0,
    };
    let mut command = CommandBuilder::new(program);
    command.env("TERM", "xterm-256color");
    if let Some(home) = std::env::var_os("USERPROFILE") {
        command.cwd(home);
    }
    let pair = native_pty_system()
        .openpty(size(cols, rows))
        .context("无法创建本地终端")?;
    let mut reader = pair.master.try_clone_reader()?;
    let mut writer = pair.master.take_writer()?;
    let mut child = pair
        .slave
        .spawn_command(command)
        .context("无法启动本地命令行")?;
    drop(pair.slave);
    // portable-pty opens ConPTY with INHERIT_CURSOR. Answer its initial DSR
    // before a resize or keyboard input can block the console handshake.
    #[cfg(windows)]
    writer.write_all(b"[1;1R")?;
    let _ = worker.output.send(Event::Connected);
    let tx = worker.output.clone();
    let mut closing = worker.stop.clone();
    let pump = thread::spawn(move || {
        let mut bytes = [0; 16384];
        let mut initial = cfg!(windows);
        while let Ok(n) = reader.read(&mut bytes) {
            if n == 0 {
                break;
            }
            let data = &bytes[..n];
            let data = if initial {
                initial = false;
                data.strip_prefix(b"[6n").unwrap_or(data)
            } else {
                data
            };
            if data.is_empty() {
                continue;
            }
            let sent = runtime.block_on(async {
                if *closing.borrow() {
                    return false;
                }
                tokio::select! {
                    _=closing.changed()=>false,
                    r=notify(&tx,Event::Output(data.to_owned()))=>r.is_ok(),
                }
            });
            if !sent {
                break;
            }
        }
    });
    let result = (|| -> Result<()> {
        while child.try_wait()?.is_none() && !*worker.stop.borrow() && !pump.is_finished() {
            let input = runtime.block_on(async {
                tokio::select! {
                    _=worker.stop.changed()=>None,
                    _=tokio::time::sleep(Duration::from_millis(80))=>Some(Input::Bytes(vec![])),
                    input=worker.input.recv()=>input,
                }
            });
            match input {
                Some(Input::Bytes(data)) if data.is_empty() => continue,
                Some(Input::Bytes(data)) => {
                    writer.write_all(&data)?;
                    writer.flush()?;
                }
                Some(Input::Resize(cols, rows)) => pair.master.resize(size(cols, rows))?,
                None => break,
            }
        }
        Ok(())
    })();
    if child.try_wait()?.is_none() {
        let _ = child.kill();
    }
    drop(writer);
    drop(pair.master);
    let _ = child.wait();
    let _ = pump.join();
    result
}

#[cfg(test)]
mod lab;
