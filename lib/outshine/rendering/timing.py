"""Use the narrowest CPU clock available in the host Python build."""

import time

if hasattr(time, "thread_time"):
    cpu_time = time.thread_time
    CPU_SCOPE = "thread"
else:
    cpu_time = time.process_time
    CPU_SCOPE = "process"
