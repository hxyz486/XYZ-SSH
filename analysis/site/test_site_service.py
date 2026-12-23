"""All service operations below use fakes. No daemon, container, or command is started."""
import unittest
from unittest.mock import patch
from site_service import NGINX, APACHE, GITLAB, HTTPD, bind, resolve, perform


class ServiceChecks(unittest.TestCase):
    def test_exact_service(self):
        for name, path, expected in [
            ('Nginx', '/etc/nginx/conf.d/site.conf', NGINX),
            ('宝塔 · Apache', '/www/server/panel/vhost/apache/site.conf', HTTPD),
            ('Apache', '/etc/apache2/sites-available/default', APACHE),
            ('GitLab · Nginx', '/var/opt/gitlab/nginx/conf/gitlab-http.conf', GITLAB),
            ('Other', '/etc/nginx/nginx.conf', None),
            ('Nginx', '/tmp/nginx.conf', None)]:
            self.assertEqual(resolve(dict(server=name, path=path), []), expected)

    def test_docker_ambiguity(self):
        def container(cid):
            return dict(image='nginx:1.25', path=f'/var/lib/docker/containers/{cid}/config.v2.json',
                        mounts=['/srv/www/nginx → /etc/nginx（只读）'])
        site = dict(server='Docker · Nginx', path='/srv/www/nginx/site.conf')
        a, b = container('a'*64), container('b'*64)
        for options in [[], [a, b], [container('some-value')], [dict(a, image='other-image')]]:
            self.assertIsNone(resolve(site, options))
        out = bind(dict(sites=[site], containers=[a]))
        self.assertIn('a'*64, out[0].start)
        self.assertNotIn('site.conf', out[0].start)
        self.assertEqual(site['service']['check'], out[0].check)
        with patch('site_service._run', side_effect=[(0, b'exited'), (0, b''), (0, b'running')]) as fake:
            self.assertEqual(perform(None, out[0], True)[0], 'running')
            self.assertEqual(fake.call_count, 3)

    def test_state_before_start(self):
        for status, start, state in [
            ((0, b'active'), True, 'running'), ((3, b'inactive'), False, 'stopped'),
            ((4, b'inactive'), True, 'unknown'), ((1, b'error'), True, 'unknown')]:
            with patch('site_service._run', return_value=status) as fake:
                self.assertEqual(perform(None, NGINX, start)[0], state)
                fake.assert_called_once_with(None, NGINX.check)
        with patch('site_service._run', side_effect=[(3, b'inactive'), (0, b''), (0, b'active')]) as fake:
            self.assertEqual(perform(None, NGINX, True)[0], 'running')
            self.assertEqual([c.args[1] for c in fake.call_args_list],[NGINX.check, NGINX.start, NGINX.check])
        with patch('site_service._run', side_effect=[(3, b'inactive'), (1, b'denied')]):
            self.assertEqual(perform(None, NGINX, True)[0], 'unknown')

