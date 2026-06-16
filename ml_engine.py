import numpy as np
import pandas as pd
import joblib
import os
from sklearn.ensemble import RandomForestClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.model_selection import train_test_split
from sklearn.metrics import classification_report, accuracy_score
from imblearn.over_sampling import SMOTE

MODEL_PATH = "rf_model.joblib"
SCALER_PATH = "scaler.joblib"

# ─── Thresholds () ──────────────────────────────
THRESHOLDS = {
    "voltage":     {"min": 180.0, "max": 260.0},
    "current":     {"min": 0.0,   "max": 20.0},
    "temperature": {"min": 0.0,   "max": 85.0},
    "vibration":   {"min": 0,     "max": 1},     # digital: 0 or 1
}


def generate_training_data(n_samples: int = 3000) -> pd.DataFrame:
    """
    Generates synthetic but realistic circuit breaker sensor data.
    Classes: 0 = Normal, 1 = Warning, 2 = Fault
    """
    np.random.seed(42)
    records = []

    # Normal operating conditions
    n_normal = int(n_samples * 0.65)
    for _ in range(n_normal):
        records.append({
            "voltage":     np.random.normal(220, 5),
            "current":     np.random.normal(8, 1.5),
            "temperature": np.random.normal(35, 4),
            "vibration":   np.random.choice([0, 1], p=[0.95, 0.05]),
            "label": 0
        })

    # Warning conditions (voltage drift, temp rise, intermittent vibration)
    n_warning = int(n_samples * 0.22)
    for _ in range(n_warning):
        records.append({
            "voltage":     np.random.normal(210, 15),
            "current":     np.random.normal(14, 2),
            "temperature": np.random.normal(65, 8),
            "vibration":   np.random.choice([0, 1], p=[0.5, 0.5]),
            "label": 1
        })

    # Fault conditions (overcurrent, overvoltage, overtemperature)
    n_fault = n_samples - n_normal - n_warning
    for _ in range(n_fault):
        fault_type = np.random.choice(["overcurrent", "overvoltage", "overtemp"])
        if fault_type == "overcurrent":
            v = np.random.normal(215, 10)
            i = np.random.normal(22, 3)
            t = np.random.normal(75, 5)
        elif fault_type == "overvoltage":
            v = np.random.normal(265, 8)
            i = np.random.normal(18, 2)
            t = np.random.normal(70, 5)
        else:
            v = np.random.normal(205, 10)
            i = np.random.normal(16, 2)
            t = np.random.normal(90, 6)
        records.append({
            "voltage": v, "current": i,
            "temperature": t, "vibration": 1,
            "label": 2
        })

    df = pd.DataFrame(records)
    df = df.clip(lower=0)  # no negative sensor values
    return df


def train_model():
    print("[ML] Training Random Forest model on synthetic data...")
    df = generate_training_data(3000)

    X = df[["voltage", "current", "temperature", "vibration"]].values
    y = df["label"].values

    # SMOTE for class balance
    sm = SMOTE(random_state=42)
    X_res, y_res = sm.fit_resample(X, y)

    # Scale features
    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X_res)

    # Train / test split
    X_train, X_test, y_train, y_test = train_test_split(
        X_scaled, y_res, test_size=0.2, random_state=42, stratify=y_res
    )

    # Train model
    model = RandomForestClassifier(
        n_estimators=100,
        max_depth=10,
        min_samples_split=5,
        random_state=42,
        n_jobs=-1
    )
    model.fit(X_train, y_train)

    # Evaluate
    y_pred = model.predict(X_test)
    acc = accuracy_score(y_test, y_pred)
    print(f"[ML] Model accuracy: {acc:.4f}")
    print(classification_report(y_test, y_pred, target_names=["Normal", "Warning", "Fault"]))

    # Save
    joblib.dump(model, MODEL_PATH)
    joblib.dump(scaler, SCALER_PATH)
    print(f"[ML] Model saved to {MODEL_PATH}")
    return model, scaler


def load_or_train():
    if os.path.exists(MODEL_PATH) and os.path.exists(SCALER_PATH):
        print("[ML] Loading existing model...")
        model = joblib.load(MODEL_PATH)
        scaler = joblib.load(SCALER_PATH)
    else:
        model, scaler = train_model()
    return model, scaler


class MLEngine:
    LABELS = {0: "Normal", 1: "Warning", 2: "Fault"}

    def __init__(self):
        self.model, self.scaler = load_or_train()

    def predict(self, voltage: float, current: float,
                temperature: float, vibration: float) -> dict:
        features = np.array([[voltage, current, temperature, vibration]])
        features_scaled = self.scaler.transform(features)
        prediction_idx = int(self.model.predict(features_scaled)[0])
        probabilities = self.model.predict_proba(features_scaled)[0]
        confidence = float(probabilities[prediction_idx])
        label = self.LABELS[prediction_idx]
        return {
            "prediction": label,
            "confidence": round(confidence, 4),
            "probabilities": {
                "Normal":  round(float(probabilities[0]), 4),
                "Warning": round(float(probabilities[1]), 4),
                "Fault":   round(float(probabilities[2]), 4),
            }
        }

    def get_fault_reason(self, voltage, current, temperature, vibration) -> str:
        reasons = []
        if voltage < THRESHOLDS["voltage"]["min"]:
            reasons.append(f"Low voltage ({voltage:.1f}V)")
        if voltage > THRESHOLDS["voltage"]["max"]:
            reasons.append(f"Overvoltage ({voltage:.1f}V)")
        if current > THRESHOLDS["current"]["max"]:
            reasons.append(f"Overcurrent ({current:.1f}A)")
        if temperature > THRESHOLDS["temperature"]["max"]:
            reasons.append(f"Overtemperature ({temperature:.1f}°C)")
        if vibration == 1:
            reasons.append("Abnormal vibration detected")
        return "; ".join(reasons) if reasons else "Anomaly detected by model"
