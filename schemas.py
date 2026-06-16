from pydantic import BaseModel, Field
from datetime import datetime
from typing import Optional, Dict


class SensorPayload(BaseModel):
    voltage: float = Field(..., ge=0, le=400, description="Voltage in Volts")
    current: float = Field(..., ge=0, le=50,  description="Current in Amps")
    temperature: float = Field(..., ge=-10, le=150, description="Temperature in Celsius")
    vibration: float = Field(..., ge=0, le=1, description="Vibration: 0=none, 1=detected")


class PredictionResult(BaseModel):
    prediction: str
    confidence: float
    probabilities: Dict[str, float]


class SensorReadingOut(BaseModel):
    id: int
    timestamp: datetime
    voltage: float
    current: float
    temperature: float
    vibration: float
    prediction: str
    confidence: float

    class Config:
        from_attributes = True


class AlertOut(BaseModel):
    id: int
    timestamp: datetime
    alert_type: str
    message: str
    voltage: Optional[float]
    current: Optional[float]
    temperature: Optional[float]
    vibration: Optional[float]
    resolved: str

    class Config:
        from_attributes = True


class SystemStatus(BaseModel):
    status: str           # Online / Degraded / Offline
    mqtt_connected: bool
    total_readings: int
    total_alerts: int
    last_prediction: Optional[str]
    last_reading_time: Optional[datetime]
    uptime_seconds: float


class WebSocketMessage(BaseModel):
    type: str             # "reading" | "alert" | "status"
    timestamp: datetime
    data: dict
