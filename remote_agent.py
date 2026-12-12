"""PhotoFinder remote GitHub Issues worker (opt-in).

Uses a fine-grained GitHub token stored in macOS Keychain by user.
No remote shell execution, no arbitrary URLs or filesystem paths from tasks.
"""
import base64, json, os, re, ssl, threading, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path
import certifi

REPO = "fifthsaw22/PhotoFinder-Remote"
BASE = "https://api.github.com/repos/"+REPO
MARKER = "<!-- photofinder-job:v1 -->"
KEYCHAIN_SERVICE = "PhotoFinder Remote GitHub"
KEYCHAIN_ACCOUNT = "fifthsaw22"
MAX_LIMIT = 150

def api(method, path, token, body=None):
    if not path.startswith("/") or "//" in path or ".." in path:
        raise ValueError("Invalid API path")
    url = BASE + path
    headers = {"Accept":"application/vnd.github+json","Authorization":"Bearer "+token,
               "X-GitHub-Api-Version":"2022-11-28","User-Agent":"PhotoFinderPro-Remote/0.1"}
    data = json.dumps(body).encode("utf-8") if body is not None else None
    if data is not None: headers["Content-Type"]="application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req,timeout=25,context=ssl.create_default_context(cafile=certifi.where())) as response:
        return json.load(response)

def parse_job(issue):
    if not isinstance(issue,dict) or issue.get("state")!="open" or issue.get("pull_request"):
        return None
    if not str(issue.get("title","")).startswith("PhotoFinder job: "):
        return None
    if (issue.get("user") or {}).get("login") != "fifthsaw22":
        return None
    body = str(issue.get("body") or "")
    if MARKER not in body:return None
    m = re.search(r"```photofinder-job\s*([\s\S]*?)```",body)
    if not m:return None
    try: job=json.loads(m.group(1))
    except (ValueError,TypeError):return None
    if not isinstance(job,dict) or job.get("version")!=1 or job.get("action")!="search":return None
    if set(job)-{"version","action","queries","limit","min_width","min_height","strict","year_from","year_to"}:return None
    queries=job.get("queries")
    if not isinstance(queries,list) or not 1<=len(queries)<=20:return None
    if any(not isinstance(q,str) or not 2<=len(q.strip())<=150 for q in queries):return None
    if not isinstance(job.get("limit",40),int) or not 1<=job.get("limit",40)<=MAX_LIMIT:return None
    for k,low,high in [("min_width",1,1920),("min_height",1,1920),("year_from",1900,2026),("year_to",1900,2026)]:
        v=job.get(k,{"min_width":600,"min_height":400,"year_from":1980,"year_to":2009}[k])
        if not isinstance(v,int) or not low<=v<=high:return None
    if not isinstance(job.get("strict",True),bool):return None
    if job.get("year_from",1980)>job.get("year_to",2009):return None
    return {"queries":[s.strip() for s in queries],"limit":job.get("limit",40),
            "min_width":job.get("min_width",600),"min_height":job.get("min_height",400),
            "strict":job.get("strict",True),"year_from":job.get("year_from",1980),"year_to":job.get("year_to",2009)}

def open_jobs(token):
    issues=api("GET","/issues?state=open&per_page=50&sort=created&direction=asc",token)
    for issue in issues:
        job=parse_job(issue)
        if job:yield issue,job

def post_comment(token,number,message):
    return api("POST",f"/issues/{int(number)}/comments",token,{"body":message})

def close_issue(token,number):
    return api("PATCH",f"/issues/{int(number)}",token,{"state":"closed"})

def keychain_token():
    import subprocess
    result=subprocess.run(["/usr/bin/security","find-generic-password","-s",KEYCHAIN_SERVICE,
        "-a",KEYCHAIN_ACCOUNT,"-w"],capture_output=True,text=True,timeout=10)
    if result.returncode:return None
    return result.stdout.strip() or None

def run_loop(on_job, on_notice, shutdown, interval=40):
    """Call from daemon thread. on_job(issue, job) must perform a queued search or reject it.
    Keep job completion in a separate worker; poll must not close until confirmed done."""
    completed=set()
    while not shutdown.is_set():
        token=keychain_token()
        if not token:continue
        try:
            for issue,job in open_jobs(token):
                number=issue["number"]
                if number in completed:continue
                try:
                    accepted=on_job(issue,job)
                    if accepted:
                        completed.add(number)
                        post_comment(token,number,"PhotoFinder: задание принято на MacBook; обработка началась.")
                except Exception as ex:
                    on_notice("Remote: "+type(ex).__name__+": "+str(ex))
        except (urllib.error.URLError, ValueError, TimeoutError) as ex:
            on_notice("Remote: "+str(ex))
        shutdown.wait(interval)
