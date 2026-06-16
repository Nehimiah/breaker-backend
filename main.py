import asyncio
import json
import time
import random
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import List, Optional, Set

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Depends, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from database import create_tables, get_db, SensorReading, AlertLog
from ml_engine import MLEngine
from mqtt_client import MQTTClient
from schemas import (
    SensorPayload, SensorReadingOut, AlertOut,
    SystemStatus, WebSocketMessage
)

# ─── Globals ────────────────────────────────────────────────────────────────
ml_engine: Optional[MLEngine] = None
mqtt_client: Optional[MQTTClient] = None
connected_ws_clients: Set[WebSocket] = set()
start_time = time.time()
last_reading: Optional[dict] = None
main_event_loop: Optional[asyncio.AbstractEventLoop] = None


# ─── Lifespan (startup / shutdown) ──────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    global ml_engine, mqtt_client, main_event_loop

    # Startup
    print("[APP] Starting up...")
    main_event_loop = asyncio.get_running_loop()
    create_tables()
    ml_engine = MLEngine()
    mqtt_client = MQTTClient(on_message_callback=handle_mqtt_message)
    mqtt_client.start()
    print("[APP] Ready.")

    yield

    # Shutdown
    if mqtt_client:
        mqtt_client.stop()
    print("[APP] Shut down.")


app = FastAPI(
    title="Circuit Breaker Predictive Maintenance API",
    description="IoT + ML backend for real-time circuit breaker condition monitoring",
    version="1.0.0",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─── Core Pipeline ───────────────────────────────────────────────────────────
def handle_mqtt_message(payload: dict):
    """Called by the MQTT subscriber thread when a new sensor reading arrives."""
    if main_event_loop is None:
        print("[PIPELINE] No main event loop captured yet — dropping reading.")
        return
    asyncio.run_coroutine_threadsafe(
        process_reading(payload), main_event_loop
    )


async def process_reading(payload: dict):
    """Full pipeline: validate → predict → store → broadcast."""
    global last_reading

    try:
        voltage     = float(payload.get("voltage", 0))
        current     = float(payload.get("current", 0))
        temperature = float(payload.get("temperature", 0))
        vibration   = float(payload.get("vibration", 0))
    except (ValueError, TypeError) as e:
        print(f"[PIPELINE] Invalid payload: {e}")
        return

    # ML inference
    result = ml_engine.predict(voltage, current, temperature, vibration)
    prediction  = result["prediction"]
    confidence  = result["confidence"]

    # Persist to database
    db: Session = next(get_db())
    try:
        reading = SensorReading(
            voltage=voltage, current=current,
            temperature=temperature, vibration=vibration,
            prediction=prediction, confidence=confidence
        )
        db.add(reading)

        # Create alert if Warning or Fault
        if prediction in ("Warning", "Fault"):
            reason = ml_engine.get_fault_reason(voltage, current, temperature, vibration)
            alert = AlertLog(
                alert_type=prediction,
                message=reason,
                voltage=voltage, current=current,
                temperature=temperature, vibration=vibration
            )
            db.add(alert)

        db.commit()
        db.refresh(reading)

        last_reading = {
            "id": reading.id,
            "timestamp": reading.timestamp.isoformat(),
            "voltage": voltage, "current": current,
            "temperature": temperature, "vibration": vibration,
            "prediction": prediction, "confidence": confidence,
            "probabilities": result["probabilities"]
        }

        # Broadcast to all WebSocket clients
        ws_message = {
            "type": "reading",
            "timestamp": datetime.utcnow().isoformat(),
            "data": last_reading
        }
        await broadcast(ws_message)

    finally:
        db.close()


async def broadcast(message: dict):
    """Send a message to every connected WebSocket client."""
    dead_clients = set()
    for ws in connected_ws_clients:
        try:
            await ws.send_text(json.dumps(message))
        except Exception:
            dead_clients.add(ws)
    connected_ws_clients.difference_update(dead_clients)


# ─── WebSocket ───────────────────────────────────────────────────────────────
@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    connected_ws_clients.add(websocket)
    print(f"[WS] Client connected. Total: {len(connected_ws_clients)}")

    # Send last known reading immediately on connect
    if last_reading:
        await websocket.send_text(json.dumps({
            "type": "reading",
            "timestamp": datetime.utcnow().isoformat(),
            "data": last_reading
        }))

    try:
        while True:
            await websocket.receive_text()  # Keep alive; clients may ping
    except WebSocketDisconnect:
        connected_ws_clients.discard(websocket)
        print(f"[WS] Client disconnected. Total: {len(connected_ws_clients)}")


# ─── REST Endpoints ───────────────────────────────────────────────────────────
@app.get("/api/status", response_model=SystemStatus)
def get_status(db: Session = Depends(get_db)):
    total_readings = db.query(SensorReading).count()
    total_alerts   = db.query(AlertLog).count()
    last_row = db.query(SensorReading).order_by(SensorReading.timestamp.desc()).first()

    return SystemStatus(
        status="Online" if (mqtt_client and mqtt_client.connected) else "Degraded",
        mqtt_connected=bool(mqtt_client and mqtt_client.connected),
        total_readings=total_readings,
        total_alerts=total_alerts,
        last_prediction=last_row.prediction if last_row else None,
        last_reading_time=last_row.timestamp if last_row else None,
        uptime_seconds=round(time.time() - start_time, 1)
    )


@app.get("/api/readings", response_model=List[SensorReadingOut])
def get_readings(
    limit: int = Query(default=50, le=500),
    prediction: Optional[str] = Query(default=None),
    db: Session = Depends(get_db)
):
    query = db.query(SensorReading).order_by(SensorReading.timestamp.desc())
    if prediction:
        query = query.filter(SensorReading.prediction == prediction)
    return query.limit(limit).all()


@app.get("/api/alerts", response_model=List[AlertOut])
def get_alerts(
    limit: int = Query(default=50, le=500),
    alert_type: Optional[str] = Query(default=None),
    db: Session = Depends(get_db)
):
    query = db.query(AlertLog).order_by(AlertLog.timestamp.desc())
    if alert_type:
        query = query.filter(AlertLog.alert_type == alert_type)
    return query.limit(limit).all()


@app.get("/api/stats")
def get_stats(db: Session = Depends(get_db)):
    """Returns aggregated statistics for the dashboard summary cards."""
    total = db.query(SensorReading).count()
    normal_count  = db.query(SensorReading).filter(SensorReading.prediction == "Normal").count()
    warning_count = db.query(SensorReading).filter(SensorReading.prediction == "Warning").count()
    fault_count   = db.query(SensorReading).filter(SensorReading.prediction == "Fault").count()

    # MTBF: average hours between fault events
    faults = db.query(SensorReading)\
               .filter(SensorReading.prediction == "Fault")\
               .order_by(SensorReading.timestamp).all()

    mtbf_hours = None
    if len(faults) >= 2:
        intervals = [
            (faults[i+1].timestamp - faults[i].timestamp).total_seconds() / 3600
            for i in range(len(faults) - 1)
        ]
        mtbf_hours = round(sum(intervals) / len(intervals), 2)

    return {
        "total_readings": total,
        "normal_count":  normal_count,
        "warning_count": warning_count,
        "fault_count":   fault_count,
        "fault_rate_pct": round(fault_count / total * 100, 2) if total else 0,
        "mtbf_hours": mtbf_hours,
    }


@app.post("/api/simulate")
async def simulate_reading(
    scenario: str = Query(default="normal",
                          description="One of: normal, warning, fault_overcurrent, fault_overvoltage, fault_overtemp")
):
    """
    Inject a synthetic sensor reading for testing without hardware.
    This is your hardware-free development endpoint.
    """
    scenarios = {
        "normal":           {"voltage": 220 + random.uniform(-5, 5),  "current": 8 + random.uniform(-1, 1),   "temperature": 35 + random.uniform(-3, 3),  "vibration": 0},
        "warning":          {"voltage": 210 + random.uniform(-10, 10), "current": 14 + random.uniform(-2, 2),  "temperature": 65 + random.uniform(-5, 5),  "vibration": random.choice([0, 1])},
        "fault_overcurrent":{"voltage": 215 + random.uniform(-5, 5),   "current": 23 + random.uniform(-2, 2),  "temperature": 75 + random.uniform(-3, 3),  "vibration": 1},
        "fault_overvoltage":{"voltage": 268 + random.uniform(-5, 5),   "current": 18 + random.uniform(-1, 1),  "temperature": 68 + random.uniform(-3, 3),  "vibration": 1},
        "fault_overtemp":   {"voltage": 205 + random.uniform(-5, 5),   "current": 16 + random.uniform(-1, 1),  "temperature": 92 + random.uniform(-3, 3),  "vibration": 1},
    }

    if scenario not in scenarios:
        raise HTTPException(status_code=400, detail=f"Unknown scenario. Choose from: {list(scenarios.keys())}")

    payload = scenarios[scenario]
    await process_reading(payload)

    return {"message": f"Simulated '{scenario}' reading injected", "payload": payload}


@app.post("/api/predict")
def predict_manual(sensor: SensorPayload):
    """Run a manual prediction without storing to the database."""
    result = ml_engine.predict(
        sensor.voltage, sensor.current,
        sensor.temperature, sensor.vibration
    )
    return result