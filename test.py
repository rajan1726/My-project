import requests

try:
    res = requests.get('http://127.0.0.1:5000/api/quiz/python', timeout=2)
    print("STATUS", res.status_code)
    print("DATA", res.text)
except Exception as e:
    print("ERROR", str(e))
