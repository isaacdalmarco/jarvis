import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import puggyterm


def test_layout_parses_workspaces_tabs_and_splits():
    sample = ("puggyterm-layout 2\nws\t1\tGeneral\t\t0\n"
              "ws\t2\tJarvis\tgreen\t0\nwin\t9\t0\t0\t1\t1\tmain\n"
              "tab\tBuild\t3\tL3\t2\t\t\nrun\t3\tclaude --resume abc\n"
              "cwd\t3\t/tmp/x\ntab\tSplit\t4\tH(L4,L5)\t1\t\t\nfuture\tline\n")
    w, t = puggyterm.parse_layout(sample)
    assert w == {"1": "General", "2": "Jarvis"}
    assert (t[0].title, t[0].workspace, t[0].panes, t[0].cwd, t[0].command) == \
        ("Build", "Jarvis", [3], "/tmp/x", "claude --resume abc")
    assert t[1].panes == [4, 5] and t[1].command == ""


def test_typed_command_is_escaped_for_applescript():
    script = puggyterm.open_tab_script('echo "hi" \\ there', "Jarvis")
    assert 'keystroke "echo \\"hi\\" \\\\ there"' in script
    assert 'keystroke "Jarvis"' in script
