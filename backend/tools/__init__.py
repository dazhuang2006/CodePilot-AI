from backend.tools.tools_agent import get_current_time, echo
from backend.tools.files import read_file
from backend.tools.search import list_dir, search_code
from backend.tools.exec import run_pytest
from backend.tools.edit import replace_in_file
from backend.tools.vcs import git_checkpoint, git_diff
from backend.tools.command import run_command

TOOLS_AGENT = [
    get_current_time,
    echo,
    read_file,
    list_dir,
    search_code,
    run_pytest,
    run_command,
    replace_in_file,
    git_checkpoint,
    git_diff,
]