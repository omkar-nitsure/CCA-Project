import re

def convert_log(input_file, output_file):
    # Regex to match the timestamp and the log message
    log_pattern = re.compile(r'^(\d{4}-\d{2}-\d{2})\s(\d{2}:\d{2}:\d{2}),(\d{3})\s+INFO\s+(.*)$')
    
    with open(input_file, 'r') as fin, open(output_file, 'w') as fout:
        for line in fin:
            line = line.strip()
            if not line:
                continue
                
            match = log_pattern.match(line)
            if not match:
                continue
                
            date, time, msec, msg = match.groups()
            
            # Reformat timestamp to YYYY-MM-DDTHH:MM:SS.mmm000
            ts = f"{date}T{time}.{msec}000"
            out_line = None

            # 1. Start scheduler
            if "writing jobs log to" in msg:
                out_line = f"{ts} start scheduler"
                
            # 2. Start memcached (special case)
            elif "memcached pinned to" in msg:
                m = re.search(r'memcached pinned to (\[.*?\]) initially \(cap=(\d+)\)', msg)
                if m:
                    cores = m.group(1).replace(' ', '')
                    out_line = f"{ts} start memcached {cores} {m.group(2)}"
                    
            # 3. Start other jobs
            elif msg.startswith("starting"):
                m = re.search(r'starting (\w+).*?on cores (\[.*?\]) threads=(\d+)', msg)
                if m:
                    job_name = m.group(1)
                    cores = m.group(2).replace(' ', '')
                    threads = m.group(3)
                    out_line = f"{ts} start {job_name} {cores} {threads}"
                    
            # 4. Pause job
            elif msg.startswith("paused"):
                m = re.search(r'paused (\w+)', msg)
                if m:
                    out_line = f"{ts} pause {m.group(1)}"
                    
            # 5. Unpause job
            elif msg.startswith("unpaused"):
                m = re.search(r'unpaused (\w+)', msg)
                if m:
                    out_line = f"{ts} unpause {m.group(1)}"
                    
            # 6. End job
            elif "finished" in msg:
                m = re.search(r'^(\w+) finished', msg)
                if m:
                    out_line = f"{ts} end {m.group(1)}"
                    
            # 7. End scheduler
            elif msg.startswith("All batch jobs complete"):
                out_line = f"{ts} end scheduler"
                
            # 8. Update cores
            elif "-> cores" in msg and not msg.startswith("unpaused"):
                # Handle standard update and the "RESTORED" update event at the end
                m = re.search(r'^(?:RESTORED )?(\w+) -> cores (\[.*?\])', msg)
                if m:
                    job_name = m.group(1)
                    cores = m.group(2).replace(' ', '')
                    out_line = f"{ts} update_cores {job_name} {cores}"

            # If a matching rule was found, write to output
            if out_line:
                fout.write(out_line + '\n')

if __name__ == "__main__":
    # Example usage:
    # This will read from 'jobs_1.txt' and write to 'formatted_jobs.txt'
    convert_log('run3/jobs_3.txt', 'run3/formatted_jobs_3.txt')
    print("Log format conversion complete!")