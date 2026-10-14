from fastapi import FastAPI, Request
import uvicorn

app = FastAPI()

@app.post("/api/v1/alerts")
async def receive_alert(request: Request):
    payload = await request.json()
    print("\n--- ?? ALERT RECEIVED FROM ALERTMANAGER ?? ---")
    print(payload)
    print("----------------------------------------------\n")
    return {"status": "success"}

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
