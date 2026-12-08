"""ssh for git (GIT_SSH_COMMAND) when the remote is laptop2, whose ssh shell is cmd.exe: git quotes the repository path
with single quotes, which cmd keeps as part of the name. This turns them into double quotes, then runs ssh.
Nearest existing: none; git's own ssh handling assumes a POSIX shell at the far end."""
import subprocess
import sys

args = sys.argv[1:]
if args:
    args[-1] = args[-1].replace("'", '"')
sys.exit(subprocess.run(["ssh", "-o", "ConnectTimeout=5", "-o", "BatchMode=yes", "-o", "LogLevel=ERROR", *args]).returncode)
