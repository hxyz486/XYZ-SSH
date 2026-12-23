from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from visibility import HIDDEN, MAX_CHARS, TRUNCATED, protected_column, protected_table, visible_value


class VisibilityTests(unittest.TestCase):
    def test_contacts_and_evidence(self):
        for key,raw in dict(姓名="明华",手机号="13000000000",email="demo@example.invalid",
                            username="test-01",login_ip="192.0.2.5",address="示例路 2 号",
                            note='{"order":"OB-123","qty":1}',file_sha256='a'*64,
                            fileHash='b'*32,worker="7",status="pending").items():
            self.assertEqual(visible_value(key,raw),raw)
        for name in ['user','customer','accounts','admins','users','app_mobile','audit']:
            self.assertFalse(protected_table(name))

    def test_known_auth_fields(self):
        for name in ['passwordHash','password_sha256','pass_word_hash','token','salt','session_id',
                     'privateKey','apiKey','密码','会话凭据','auth_code','session_token']:
            self.assertTrue(protected_column(name),name)
            self.assertEqual(visible_value(name,"test"),HIDDEN)
        for name in ['appconfig','userSettings','credentials','sessions','oauth_tokens']:
            self.assertTrue(protected_table(name),name)

    def test_nested_content(self):
        for value in ['{"password_hash":"fixture"}','{\n "passwordHash": "fixture"}',
                      '{"salt":1}','pwHash = test','Bearer fixture-only',
                      'https://user:test@example.invalid','验证码=123','{"privateKey":"fixture"}',
                      "-----BEGIN OPENSSH PRIVATE KEY-----"]:
            self.assertEqual(visible_value('note',value),HIDDEN,value)

    def test_limits(self):
        self.assertEqual(visible_value("订单","字"*(MAX_CHARS+1)),"字"*MAX_CHARS+TRUNCATED)
        self.assertIsNone(visible_value("id",None))
        self.assertEqual(visible_value("id","NULL"),"NULL")
        self.assertIn("二进制",visible_value("photo",b"foo"))
        self.assertEqual(visible_value("name","a\x00b"),"a�b")
