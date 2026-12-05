"""Kaynak ölçer yalnız sentetik süreç sayaçlarıyla sınanır; cihaz açılmaz."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace as NS
import pytest


def module():
    spec=importlib.util.spec_from_file_location('voice_perf_test',Path(__file__).parents[3]/'scripts/voice_performance.py')
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m


def test_cpu_scale_uses_intervals_and_excludes_reused_pid():
    m=module()
    one,machine=m.cpu_interval({(1,10):2,(2,20):9},{(1,10):2.2,(2,21):15},.1,8)
    assert one==pytest.approx(200) and machine==pytest.approx(25)
    assert m.cpu_interval({}, {(3,30):100},.1,8)==(0,0)


class Gone(Exception):pass
class Denied(Exception):pass


class Process:
    def __init__(self,pid,rss,cpu,children=()):
        self.pid,self.rss,self.cpu,self.family=pid,rss,cpu,children
    def is_running(self):return True
    def create_time(self):return 10
    def children(self,recursive):assert recursive;return self.family
    def memory_info(self):return NS(rss=self.rss,private=self.rss*2,num_page_faults=4)
    def cpu_times(self):return NS(user=self.cpu,system=1)


def test_tree_sum_and_missing_process_are_explicit():
    m=module();child=Process(2,2*1048576,2);denied=Process(3,0,0)
    def fail():raise Denied()
    denied.memory_info=fail
    root=Process(1,1048576,1,[child,denied])
    ps=NS(NoSuchProcess=Gone,AccessDenied=Denied,virtual_memory=lambda:NS(available=123*1048576),swap_memory=lambda:NS(used=4*1048576))
    row,counters=m.sample(root,10,ps)
    assert row['rss_mib']==3 and row['private_commit_mib']==6
    assert row['processes']==2 and row['partial_processes']==1
    assert row['page_faults_soft_and_hard']==8 and row['system_available_mib']==123
    assert counters=={(1,10):2,(2,10):3}
    with pytest.raises(ValueError):m.sample(root,11,ps)


def test_wrong_host_rejected_without_reading_command_or_environment():
    m=module()
    class Host:
        def exe(self):return str(m.ROOT/'unrelated.exe')
        def cmdline(self):raise AssertionError('Komut satırı okunamaz')
        def environ(self):raise AssertionError('Environment okunamaz')
    with pytest.raises(ValueError):m.identify(1,NS(Process=lambda pid:Host()))


def test_cli_list_has_no_sampling_or_audio(monkeypatch,capsys):
    m=module()
    monkeypatch.setattr('sys.argv',['voice_performance.py','--list'])
    monkeypatch.setattr('psutil.process_iter',lambda attrs:[])
    monkeypatch.setattr(m,'sample',lambda *args:pytest.fail('Listeleme örnekleme başlatamaz'))
    assert m.main()==0 and capsys.readouterr().out==''


def test_phase07_reports_are_separate_and_cannot_summarize_other_paths(monkeypatch,tmp_path):
    import json
    m=module();monkeypatch.setattr(m,'ROOT',tmp_path)
    monkeypatch.setattr('sys.argv',['voice_performance.py','--pid','1','--seconds','1','--group','phase07','--phase','launcher_visible'])
    monkeypatch.setattr(m,'identify',lambda *args:(object(),10))
    monkeypatch.setattr(m,'metadata',lambda *args:dict(logical_cpus=8))
    def cancelled(*args):raise KeyboardInterrupt()
    monkeypatch.setattr(m,'sample',cancelled)
    assert m.main()==1
    assert len(list((tmp_path/'.nova-smoke/phase07/performance').rglob('report.json')))==1
    assert not (tmp_path/'.nova-smoke/phase06').exists()
    monkeypatch.setattr('sys.argv',['voice_performance.py','--group','phase07','--csv',str(tmp_path/'outside.csv'),'--window','1','2'])
    with pytest.raises(SystemExit):m.main()


def test_window_summary_weights_cpu_and_empty_is_unknown():
    m=module();base=dict(partial_processes=0,first_seen_processes=0,system_available_mib=1000,system_swap_used_mib=1)
    rows=[dict(base,interval_seconds=.1,rss_mib=100,cpu_machine_percent=10),
          dict(base,interval_seconds=.3,rss_mib=200,cpu_machine_percent=30)]
    result=m.summarize(rows)
    assert result['mean_cpu_machine_percent']==pytest.approx(25)
    assert result['mean_combined_rss_mib']==pytest.approx(175)
    assert result['sampled_peak_combined_rss_mib']==200
    assert m.summarize([])['mean_cpu_machine_percent'] is None
    assert m.summarize([])['sampled_peak_combined_rss_mib'] is None


@pytest.mark.parametrize('failure,expected',[(KeyboardInterrupt,'cancelled'),(ValueError,'host_lost_or_inaccessible')])
def test_cancel_or_host_loss_keeps_partial_report_without_touching_host(monkeypatch,tmp_path,failure,expected):
    import json
    m=module();monkeypatch.setattr(m,'ROOT',tmp_path)
    monkeypatch.setattr('sys.argv',['voice_performance.py','--pid','1','--seconds','1'])
    monkeypatch.setattr(m,'identify',lambda pid,ps:(object(),10))
    monkeypatch.setattr(m,'metadata',lambda *args:dict(logical_cpus=8))
    def fail(*args):raise failure()
    monkeypatch.setattr(m,'sample',fail)
    assert m.main()==1
    reports=list(tmp_path.rglob('report.json'));assert len(reports)==1
    report=json.loads(reports[0].read_text(encoding='utf-8'))
    assert report['status']==expected and report['samples']==0
    assert report['sampled_peak_combined_rss_mib'] is None
