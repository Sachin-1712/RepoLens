import httpx

base_url = "http://localhost:8000"
repo_id = 2

status_resp = httpx.get(f"{base_url}/api/v1/repositories/{repo_id}")
data = status_resp.json()
print(f"Status: {data.get('status')}")
