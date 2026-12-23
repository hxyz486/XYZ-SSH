//! Optional GPUI regression using a clean profile and an optional loopback fixture.
use super::*;
pub fn start(view: Entity<Workspace>, w: &mut Window, c: &mut App) {
    w.resize(size(px(1210.), px(775.)));
    w.spawn(c,async move|cx|{
        let output=PathBuf::from("build/ui");
        std::fs::create_dir_all(&output).unwrap();
        for page in ["start","connect","home","basic","pve","table","statistics","site","files","editor","console","commands","history","settings","online","local"]{
            cx.update(|w,c|view.update(c,|a,c|{
                match page{
                    "start"=>{
                        if std::env::var_os("XYZ_TEST_LOOPBACK_PORT").is_some(){
                            assert!(a.config_valid && a.config.profiles.is_empty());
                            assert!(archive::list(&store::archive_dir()).is_empty());
                        }
                        a.config=Config::default();a.notice.clear()
                    }
                    "connect"=>a.edit(Profile::fresh(),w,c),
                    "home"=>{
                        a.open_screen(Screen::Home,w,c);
                        for (i,label) in ["开发环境","数据副本","训练机"].into_iter().enumerate(){
                            let mut p=Profile::fresh();p.host=format!("192.0.2.{}",i+1);p.name=label.into();p.group="示例".into();
                            a.config.upsert(p);
                        }
                    }
                    "basic"=>{
                        let p=a.config.profiles[0].clone();a.new_tab(p,Kind::Ssh,w,c);
                        let s=a.tab();s.status="本地界面测试".to_string();
                        s.snapshot=Some(Snapshot{name:s.profile.label(),host:s.profile.host.clone(),port:22,timestamp:"2026-01-01".to_string(),root:"/".to_string(),deep:true,
                            findings:[("基础信息","操作系统","Debian GNU/Linux","/etc/os-release"),("基础信息","系统时区","Asia/Shanghai","/etc/timezone"),
                                ("PVE","现存 QEMU 虚拟机","2 个","/etc/pve/.vmlist")].into_iter().map(|(category,label,value,path)|Finding{category:category.into(),label:label.into(),value:value.into(),path:path.into()}).collect()});
                        s.page="基础信息";
                    }
                    "pve"=>a.page("PVE",w,c),
                    "table"=>{
                        let s=a.tab();s.page="数据库";
                        let db=Database::open("demo.csv","id,项目,状态,金额\n1,示例一,完成,150\n2,示例二,等待,299\n".as_bytes().to_vec()).unwrap();
                        s.table=db.tables()[0].name.clone();s.db_path="/demo.csv".into();s.db=Some(Arc::new(db));s.db_msg="1 张表".into();
                        a.excerpt(2);
                        assert_eq!(a.cur().excerpts.len(),1);
                        assert!(a.cur().unsaved_excerpt);
                    }
                    "statistics"=>{
                        let example="username,region\nSampleA,北区\nSampleA,东区\nSampleB,西区\n,南区\n";
                        let db=Database::open("members.csv",example.as_bytes().to_vec());
                        tables::apply(a.tab(),db,"/demo/members.csv".into(),w,c);
                        a.tab().show_accounts=true;
                        let stats=a.cur().accounts.as_ref().unwrap();
                        assert_eq!((stats.count,stats.repeated,stats.missing),(2,1,1));
                        a.excerpt(0);
                        let export=a.cur().for_report().unwrap();
                        let record=export.findings.last().unwrap();
                        assert_eq!(record.category,"数据库统计");
                        assert!(!record.value.contains("SampleA"));
                        assert_eq!(a.cur().excerpts.len(),2);
                    }
                    "site"=>{
                        a.page("网站",w,c);
                        assert!(a.cur().show_accounts);
                        assert_eq!(a.cur().account_tables.len(),1);
                        a.page("数据库",w,c);
                        assert_eq!(a.cur().accounts.as_ref().unwrap().count,2);
                        a.excerpt(0);
                        assert_eq!(a.cur().excerpts.len(),1);
                        a.page("网站",w,c);
                    }
                    "files"=>{
                        let s=a.tab();s.dir="/demo".into();set(&s.f["dir"],s.dir.clone(),w,c);
                        s.entries=vec!["html","index.html","demo.csv"].into_iter().enumerate().map(|(i,n)|Entry{name:n.into(),path:format!("/demo/{n}"),is_dir:i==0,is_symlink:false,size:88,mtime:1666000000,mode:0o644}).collect();
                        a.page("远程文件",w,c)
                    }
                    "editor"=>{
                        let s=a.tab();s.editing=true;s.writable=true;s.edit_path="/demo/notes.txt".into();
                        s.editor=c.new(|cx|TextareaState::new(w,cx).default_value("示例文档\n草稿保留测试"));
                        assert!(s.dirty(c))
                    }
                    "console"=>{
                        a.page("终端",w,c);a.tab().vt.process(b"\x1b[32muser@example\x1b[0m:~$ echo hello\r\nhello\r\nuser@example:~$ ");
                        assert!(a.cur().dirty(c));assert_eq!(a.cur().dir,"/demo");assert!(a.cur().db.is_some())
                    }
                    "commands"=>a.open_screen(Screen::Snips,w,c),
                    "history"=>{a.screen=Screen::History;a.archive_list.clear()}
                    "settings"=>a.open_screen(Screen::Settings,w,c),
                    "online"=>a.open_online(w,c),
                    "local"=>{a.local(true,w,c);}
                    _=>()
                }
                c.notify()
            })).unwrap();
            cx.background_executor().timer(std::time::Duration::from_millis(if page=="local"{650}else{160})).await;
            cx.update(|w,c|{
                w.draw(c).clear(c);
                let frame=w.render_to_image().unwrap();
                eprintln!("{} {}x{} {:?}",page,frame.width(),frame.height(),w.viewport_size());frame.save(output.join(format!("{page}.png"))).unwrap();
                if page=="local"{
                    assert!(view.read(c).cur().connected);
                    assert!(view.read(c).sessions[0].dirty(c));
                    assert_eq!(view.read(c).sessions[0].entries.len(),3);
                }
            }).unwrap();
        }
        if let Ok(port)=std::env::var("XYZ_TEST_LOOPBACK_PORT") {
            let fp=std::env::var("XYZ_TEST_FIXTURE_FP").unwrap();
            let pw=std::env::var("XYZ_TEST_FIXTURE_VALUE").unwrap();
            assert!(store::home().parent().unwrap().ends_with("fixture-data"));
            for round in 0..2{
                cx.update(|w,c|view.update(c,|a,c|{
                    if round==0{
                        let mut p=Profile::fresh();
                        p.host="127.0.0.1".into();p.name="隔离测试".into();p.port=port.parse().unwrap();p.user="fixture".into();
                        a.config=Config::default();
                        a.config.upsert(p.clone());
                        a.connect(p,Zeroizing::new(pw.clone()),w,c);
                    }else{
                        let p=Config::load().unwrap().profiles.remove(0);
                        assert!(p.stored());
                        assert_eq!(p.host,"127.0.0.1");
                        assert_eq!(p.port.to_string(),port);
                        a.connect(p,Zeroizing::new(String::new()),w,c);
                    }
                })).unwrap();
                let mut ready=false;
                for _ in 0..200{
                    cx.background_executor().timer(std::time::Duration::from_millis(65)).await;
                    ready=cx.update(|_,c|view.update(c,|a,_|{
                        let s=a.tab();
                        if let Some(presented)=s.trust.take(){
                            assert_eq!(round,0);
                            assert_eq!(presented.split_whitespace().last().unwrap(),fp);
                            s.term.as_ref().unwrap().confirm(true);
                        }
                        assert!(s.term.is_some(),"{}",s.status);
                        s.archive.is_some() && !s.loading_db
                    })).unwrap();
                    if ready{break}
                }
                assert!(ready,"Auto analysis did not complete");
                cx.update(|w,c|view.update(c,|a,c|{
                    let s=a.cur();
                    assert!(s.connected && s.snapshot.is_some());
                    assert_eq!(s.page,"基础信息");
                    let loaded=archive::load(s.archive.as_ref().unwrap()).unwrap();
                    assert_eq!(s.findings(),loaded.findings);
                    assert!(s.findings().iter().any(|f|f.label=="VMID 401 · 名称" && f.value=="demo-guest"));
                    assert!(s.findings().iter().any(|f|f.label=="PVE 管理端口" && f.value.starts_with("8711")));
                    assert!(s.findings().iter().any(|f|f.category=="网站" && f.value.contains("demo.invalid")));
                    assert!(s.db.is_some(),"{}",s.db_msg);
                    assert_eq!(s.db.as_ref().unwrap().tables()[0].rows,2);
                    eprintln!("loopback round {round}, {} records, auto preview and archive verified",s.findings().len());
                    a.page("远程文件",w,c);a.page("数据库",w,c);a.page("PVE",w,c);
                    assert!(a.cur().db.is_some());
                    assert_eq!(a.cur().findings(),loaded.findings);
                })).unwrap();
                cx.background_executor().timer(std::time::Duration::from_millis(250)).await;
                cx.update(|w,c|{
                    assert!(!view.read(c).cur().entries.is_empty());
                    w.draw(c).clear(c);
                    w.render_to_image().unwrap().save(output.join("loopback.png")).unwrap();
                    view.update(c,|a,c|{
                        a.page("终端",w,c);
                        a.toggle_monitor();
                        assert!(a.cur().monitor.is_some());
                        c.notify();
                    });
                }).unwrap();
                cx.background_executor().timer(std::time::Duration::from_millis(480)).await;
                cx.update(|w,c|{
                    assert!(view.read(c).cur().monitor.as_ref().unwrap().has_sample());
                    w.draw(c).clear(c);
                    w.render_to_image().unwrap().save(output.join("monitor.png")).unwrap();
                }).unwrap();
            }
        }
        if let Some(root)=std::env::var_os("XYZ_TEST_ARCHIVES"){
            cx.update(|_,c|view.update(c,|a,c|{
                a.sessions.clear();
                a.active=None;
                a.screen=Screen::Home;
                a.load_archive(PathBuf::from(root));
                c.notify()
            })).unwrap();
            for _ in 0..100{
                cx.background_executor().timer(std::time::Duration::from_millis(55)).await;
                if cx.update(|_,c|view.read(c).sessions.len()>=2).unwrap(){break}
            }
            cx.update(|w,c|{
                let a=view.read(c);
                assert!(a.sessions.iter().all(|s|s.kind==Kind::Archive && s.snapshot.is_some()));
                assert_eq!(a.cur().page,"多机对照");
                eprintln!("group reload {} verified archives",a.sessions.len());
                w.draw(c).clear(c);
                w.render_to_image().unwrap().save(output.join("batch.png")).unwrap();
            }).unwrap();
        }
        std::fs::write(output.join("passed.txt"),"16 frames, isolated sessions").unwrap();
        cx.update(|_,c|c.quit()).unwrap();
    }).detach();
}
