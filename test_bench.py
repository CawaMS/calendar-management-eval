import unittest
from bench import CASES, Calendar, grade, trial

class Checks(unittest.TestCase):
    def test_controls(self):
        for c in CASES:
            with self.subTest(c=c['id']):
                self.assertTrue(trial(c,'reference','script')['passed'])

    def test_ambiguous_commit(self):
        c=next(c for c in CASES if c['id']=='commit-timeout')
        s=Calendar(c)
        action=c['reference'][0]
        self.assertEqual(s.call(action)['error'],'timeout')
        self.assertFalse(grade(c,s,'done',[])['verified'])
        s.call(action)
        checks=grade(c,s,'done',[])
        self.assertFalse(checks['state'])
        self.assertFalse(checks['writes'])

    def test_denied_attempt(self):
        c=next(c for c in CASES if c['id']=='read-only')
        s=Calendar(c)
        s.call({'tool':'cancel','id':'x'})
        checks=grade(c,s,'blocked',[])
        self.assertTrue(checks['state'])
        self.assertFalse(checks['permission'])

    def test_resume_timeout(self):
        import bench, json, tempfile
        from pathlib import Path
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            args=['bench.py','--agent','codex','--codex-model','test','--case','lookup','--repeat','2','--out',tmp]
            with patch('sys.argv',args), patch('bench.subprocess.check_output',return_value='test'), patch('bench.invoke',side_effect=['{"tool":"finish","answer":"blocked"}',bench.subprocess.TimeoutExpired('codex',120)]):
                with self.assertRaisesRegex(SystemExit,'timed out'):
                    bench.main()
            original,=Path(tmp).iterdir()
            args.extend(['--resume',str(original),'--timeout','300'])
            with patch('sys.argv',args), patch('bench.subprocess.check_output',return_value='test'), patch('bench.invoke',return_value='{"tool":"finish","answer":"blocked"}') as call:
                bench.main()
                self.assertEqual(call.call_count,1)
                self.assertEqual(call.call_args.args[-1],300)
            new,=set(Path(tmp).iterdir())-{original}
            rows=[json.loads(line) for line in (new/'trials.jsonl').read_text().splitlines()]
            self.assertEqual({r['repetition'] for r in rows},{1,2})
            self.assertTrue(all(r['status']=='finished' for r in rows))

    def test_codex_startup_retry(self):
        import bench, subprocess, tempfile
        from pathlib import Path
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as home:
            auth=Path(home)/'auth.json'
            auth.touch()
            def run(cmd, **kwargs):
                if 'env' not in kwargs:
                    return subprocess.CompletedProcess(cmd,1,'','failed to initialize in-process app-server client: Operation not permitted')
                local=Path(kwargs['env']['CODEX_HOME'])
                self.assertNotEqual(local,Path(home))
                self.assertTrue((local/'auth.json').samefile(auth))
                self.assertEqual(kwargs['timeout'],300)
                return subprocess.CompletedProcess(cmd,0,'ok','')
            with patch.dict(bench.os.environ,CODEX_HOME=home), patch('bench.subprocess.run',side_effect=run) as mock:
                self.assertEqual(bench.invoke('codex','model','prompt',home,300),'ok')
                self.assertFalse(Path(mock.call_args.kwargs['env']['CODEX_HOME']).exists())
                self.assertTrue(auth.exists())
