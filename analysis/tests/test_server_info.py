"""Local-only checks of metadata, procfs, configuration and source boundaries."""
from pathlib import Path
from types import SimpleNamespace
import io
import stat
import sys
import threading
import unittest

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / 'site')]
from remote import SftpTree
from server_info import system_info, service_info, finish_info


class Files:
    def __init__(self):
        self.data = {
            '/proc/sys/kernel/osrelease':b'6.8.0-demo\n',
            '/proc/stat':b'cpu  1 2 3\nbtime 1704067200\n',
            '/proc/meminfo':b'MemTotal: 2097152 kB\n',
            '/proc/uptime':b'3601.00 2.09\n',
            '/proc/cpuinfo':b'model name : test CPU\n',
            '/var/log/dmesg':b'Linux version 4.8-older (demo)\n',
            '/etc/hostname':b'server.test\n',
            '/etc/ssh/sshd_config':b'# Port 25\r\nPort 2222 # demo\r\nPort 0\r\nPort 65536\r\nMatch User test\r\n  Port 55\r\n',
            '/etc/my.cnf':b'[client]\nport=5000\n[mysqld]\nport=3309\n',
            '/var/log/secure':b'sshd[1]: Server listening on :: port 22.\nsshd[2]: Accepted publickey for test from 192.0.2.1 port 60000 ssh2\n'
        }
        self.opened=[]
    def get_channel(self):return self
    def settimeout(self,seconds):pass
    def lstat(self,p):
        if p=='/etc/localtime':return SimpleNamespace(st_mode=stat.S_IFLNK)
        if p in self.data:
            return SimpleNamespace(st_mode=stat.S_IFREG,st_size=0 if p.startswith('/proc/') else len(self.data[p]))
        if any(k.startswith(p+'/') for k in self.data):return SimpleNamespace(st_mode=stat.S_IFDIR)
        raise FileNotFoundError(2,'not present')
    def readlink(self,p):
        assert p=='/etc/localtime'
        return '../usr/share/zoneinfo/Asia/Shanghai'
    def open(self,p,mode):
        assert mode=='rb'
        self.opened.append(p)
        return io.BytesIO(self.data[p])


class HostInfo(unittest.TestCase):
    def read(self,f,scope='/'):
        tree=SftpTree(f,threading.Event(),False,scope)
        report={'mode':'quick','items':[]}
        system_info(tree,report)
        if scope=='/':service_info(tree,report)
        finish_info(report)
        self.assertEqual(tree.bytes,sum(len(f.data[p]) for p in f.opened))
        return {v['title']:v for v in report['basicInfo']}

    def test_live_data_outranks_boot_log(self):
        f=Files()
        data=self.read(f)
        self.assertNotIn('/var/log/dmesg',f.opened)
        self.assertNotIn('/etc/localtime',f.opened)
        self.assertEqual(data['系统时区']['value'],'Asia/Shanghai')
        self.assertEqual(data['内核版本']['status'],'实时')
        self.assertEqual(data['内核版本']['value'],'6.8.0-demo')
        self.assertEqual(data['运行时间']['value'],'0 天 1 小时 0 分钟')
        self.assertEqual(data['内存']['value'],'2.00 GiB')
        self.assertEqual(data['处理器']['value'],'test CPU')
        self.assertEqual(data['最近开机']['value'],'2024-01-01 08:00:00 北京时间')
        self.assertEqual(data['sshd 配置']['value'],'2222')
        self.assertEqual(data['sshd 历史监听']['value'],'22')
        self.assertEqual(data['数据库服务']['value'],'3309')
        self.assertNotIn('60000',str(data))

    def test_scope_and_missing_proc(self):
        f=Files()
        self.assertEqual(self.read(f,'/var/www'),{})
        self.assertFalse(f.opened)
        f.data={k:v for k,v in f.data.items() if not k.startswith('/proc/')}
        result=self.read(f)
        self.assertEqual(result['内核版本']['status'],'启动日志')
        self.assertEqual(result['内核版本']['value'],'4.8-older')
        self.assertNotIn('运行时间',result)
        self.assertNotIn('最近开机',result)
