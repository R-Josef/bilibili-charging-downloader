# -*- coding: utf-8 -*-
"""download_one 失败诊断/重试单测: 不联网、不真跑 BBDown.

覆盖的改动:
1. 失败时把 BBDown 输出尾巴(UTF-8 / GBK 两种编码)带进 error, 不再是光秃秃的 exit=1
2. exit!=0 自动重试一次, 第二次成功就算成功
3. should_abort(用户暂停) 后不再重试
"""
import os, sys, tempfile, time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server.services import bili_dl

results = []
POPENS = []      # 每次 Popen 的退出码(按顺序弹)
WRITE_LOG = b''  # 假的 BBDown 输出
CMDS = []        # 每次 Popen 的完整参数(验证重试换了参数)


class FakeProc:
    def __init__(self, rc):
        self.rc = rc

    def wait(self, timeout=None):
        return self.rc

    def kill(self):
        pass


def fake_popen(cmd, cwd=None, stdout=None, stderr=None):
    CMDS.append(list(cmd))
    if stdout is not None and WRITE_LOG:
        stdout.write(WRITE_LOG)
        stdout.flush()
    rc = POPENS.pop(0) if POPENS else 0
    return FakeProc(rc)


def check(name, fn):
    try:
        fn()
        results.append((name, 'PASS'))
        print(f'  [PASS] {name}')
    except Exception as e:
        results.append((name, 'FAIL', str(e)))
        print(f'  [FAIL] {name}: {e}')


# 打桩: 不找真 BBDown, 不真起进程, 不真等3秒
bili_dl.find_bbdown = lambda: 'BBDown.exe'
bili_dl.subprocess.Popen = fake_popen
_orig_sleep = time.sleep
time.sleep = lambda s: None


# ---------- 1. 日志尾巴(UTF-8) ----------
def t1():
    global WRITE_LOG
    d = tempfile.mkdtemp()
    p = os.path.join(d, 'bb.log')
    with open(p, 'wb') as f:
        f.write('第一行\n[ERROR] 分片下载失败: HTTP 403\n任务未完成\n'.encode('utf-8'))
    tail = bili_dl._read_log_tail(p)
    assert 'HTTP 403' in tail, tail
    assert '任务未完成' in tail, tail


# ---------- 2. 日志尾巴(GBK) ----------
def t2():
    d = tempfile.mkdtemp()
    p = os.path.join(d, 'bb_gbk.log')
    with open(p, 'wb') as f:
        f.write('下载失败: 服务器拒绝访问\n'.encode('gbk'))
    tail = bili_dl._read_log_tail(p)
    assert '服务器拒绝访问' in tail, tail


# ---------- 3. 空日志/不存在日志不炸 ----------
def t3():
    d = tempfile.mkdtemp()
    p = os.path.join(d, 'empty.log')
    open(p, 'wb').close()
    assert bili_dl._read_log_tail(p) == ''
    assert bili_dl._read_log_tail(os.path.join(d, '不存在.log')) == ''


# ---------- 4. 失败时 error 带上日志尾巴 ----------
def t4():
    global WRITE_LOG
    POPENS[:] = [1]
    WRITE_LOG = '[ERROR] HTTP 403 Forbidden\n'.encode('utf-8')
    d = tempfile.mkdtemp()
    ok, err = bili_dl.download_one('123', d, attempts=1)
    assert ok is False, ok
    assert 'HTTP 403' in err, err
    WRITE_LOG = b''


# ---------- 5. 首次失败 -> 重试成功 ----------
def t5():
    POPENS[:] = [1, 0]
    d = tempfile.mkdtemp()
    ok, err = bili_dl.download_one('456', d, attempts=2)
    assert ok is True, (ok, err)
    assert err is None
    assert POPENS == [], f'应该尝试了两次, 剩余 {POPENS}'


# ---------- 6. should_abort 后不重试 ----------
def t6():
    POPENS[:] = [1, 0]
    calls = {'n': 0}

    def abort():
        calls['n'] += 1
        return calls['n'] > 1        # 第一次False(允许开始), 之后True(暂停了)

    d = tempfile.mkdtemp()
    ok, err = bili_dl.download_one('789', d, should_abort=abort, attempts=2)
    assert ok is False
    assert POPENS == [0], f'不该重试, 剩余 {POPENS}'


# ---------- 7. 两次都失败 -> 最后一次的原因 ----------
def t7():
    global WRITE_LOG
    POPENS[:] = [1, 1]
    WRITE_LOG = '[ERROR] 磁盘空间不足\n'.encode('utf-8')
    d = tempfile.mkdtemp()
    ok, err = bili_dl.download_one('999', d, attempts=2)
    assert ok is False
    assert '磁盘空间不足' in err, err
    WRITE_LOG = b''


# ---------- 8. 按报错挑重试参数 ----------
def t8():
    f403 = bili_dl._retry_flags('1: ... 开始下载P1音频... | net_http_message_not_success_statuscode_reason, 403, Forbidden')
    assert '--allow-pcdn' in f403 and '--force-http' in f403 and '--force-replace-host' in f403, f403
    fmt = bili_dl._retry_flags('1: ... 开始下载P1视频... | 服务器可能并不支持多线程下载, 请使用 --multi-thread false 关闭多线程')
    assert fmt == ['--multi-thread', 'false'], fmt
    assert bili_dl._retry_flags('1: timeout') == []
    assert bili_dl._retry_flags('') == []


# ---------- 9. 403 失败 -> 第二次换降级参数重试并成功 ----------
def t9():
    global WRITE_LOG
    POPENS[:] = [1, 0]
    CMDS.clear()
    WRITE_LOG = '开始下载P1音频...\nnet_http_message_not_success_statuscode_reason, 403, Forbidden\n'.encode('utf-8')
    d = tempfile.mkdtemp()
    ok, err = bili_dl.download_one('4031', d, attempts=2)
    assert ok is True, (ok, err)
    assert len(CMDS) == 2, CMDS
    assert '--allow-pcdn' not in CMDS[0], '第一次应该用默认参数'
    assert '--allow-pcdn' in CMDS[1] and '--force-http' in CMDS[1], CMDS[1]
    WRITE_LOG = b''


# ---------- 10. 多线程报错 -> 第二次加 --multi-thread false ----------
def t10():
    global WRITE_LOG
    POPENS[:] = [1, 0]
    CMDS.clear()
    WRITE_LOG = '开始下载P1视频...\n服务器可能并不支持多线程下载, 请使用 --multi-thread false 关闭多线程\n'.encode('utf-8')
    d = tempfile.mkdtemp()
    ok, err = bili_dl.download_one('mt1', d, attempts=2)
    assert ok is True, (ok, err)
    assert '--multi-thread' not in CMDS[0], CMDS[0]
    i = CMDS[1].index('--multi-thread')
    assert CMDS[1][i + 1] == 'false', CMDS[1]
    WRITE_LOG = b''


# ---------- 11. remove_temp_dir: 只删 <下载目录>/<aid> 这一个目录 ----------
def t11():
    import shutil
    d = tempfile.mkdtemp()
    aid_dir = os.path.join(d, 'cleanA')
    os.makedirs(os.path.join(aid_dir, 'sub'))
    with open(os.path.join(aid_dir, 'sub', '00001_x.vclip'), 'wb') as fp:
        fp.write(b'x' * 100)
    other = os.path.join(d, 'otherAid')
    os.makedirs(other)
    keep_file = os.path.join(d, 'video.mp4')
    with open(keep_file, 'wb') as fp:
        fp.write(b'y' * 10)
    assert bili_dl.remove_temp_dir(d, 'cleanA') is True
    assert not os.path.exists(aid_dir)
    assert os.path.isdir(other) and os.path.exists(keep_file), '别的目录/文件不能被删'
    assert bili_dl.remove_temp_dir(d, 'cleanA') is False, '目录已不在应返回False'
    assert bili_dl.remove_temp_dir(d, '') is False
    shutil.rmtree(d, ignore_errors=True)


# ---------- 12. 下载成功后清掉失败那轮留下的临时目录 ----------
def t12():
    POPENS[:] = [0]
    CMDS.clear()
    d = tempfile.mkdtemp()
    aid_dir = os.path.join(d, 'ok1')
    os.makedirs(aid_dir)
    with open(os.path.join(aid_dir, '00001_ok1.vclip'), 'wb') as fp:
        fp.write(b'x' * 50)
    ok, err = bili_dl.download_one('ok1', d, attempts=2)
    assert ok is True and err is None, (ok, err)
    assert not os.path.exists(aid_dir), '成功后 aid 临时目录应被清掉'
    assert os.path.isdir(d), '下载目录本身要保留'


# ---------- 13. 下载失败不删临时目录(留给重试/排查) ----------
def t13():
    POPENS[:] = [1, 1]
    d = tempfile.mkdtemp()
    aid_dir = os.path.join(d, 'bad1')
    os.makedirs(aid_dir)
    with open(os.path.join(aid_dir, '00001_bad1.vclip'), 'wb') as fp:
        fp.write(b'x' * 50)
    ok, err = bili_dl.download_one('bad1', d, attempts=2)
    assert ok is False
    assert os.path.isdir(aid_dir), '失败时别删临时目录'


for name, fn in [('1.日志尾巴UTF-8', t1), ('2.日志尾巴GBK', t2), ('3.空日志不炸', t3),
                 ('4.失败原因带日志尾巴', t4), ('5.失败自动重试成功', t5),
                 ('6.暂停后不重试', t6), ('7.两次失败取最后原因', t7),
                 ('8.按报错挑重试参数', t8), ('9.403失败换降级参数重试', t9),
                 ('10.多线程报错换--multi-thread false', t10),
                 ('11.remove_temp_dir只删aid目录', t11),
                 ('12.成功后清掉临时目录', t12), ('13.失败不删临时目录', t13)]:
    check(name, fn)

time.sleep = _orig_sleep

print('\n========== 汇总 ==========')
passed = sum(1 for r in results if r[1] == 'PASS')
print(f'{passed}/{len(results)} PASS')
sys.exit(0 if passed == len(results) else 1)
