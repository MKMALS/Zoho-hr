import os
import random
from datetime import datetime
from typing import Optional

from fastapi import FastAPI, Form, Depends, HTTPException
from sqlalchemy import create_engine, Column, Integer, String, DateTime, Boolean
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
import httpx
from twilio.rest import Client # Twilio Import

# 1. CONFIG & DATABASE SETUP
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Smart DB Switch (Railway Postgres vs Local SQLite)
DATABASE_URL = os.getenv("DATABASE_URL")
if DATABASE_URL and DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

if not DATABASE_URL:
    db_path = os.path.join(BASE_DIR, "app.db")
    DATABASE_URL = f"sqlite:///{db_path}"

engine = create_engine(DATABASE_URL)
Base = declarative_base()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

app = FastAPI(title="Codoz HR Bot - With OTP")

# Load Env Vars
WORKABLE_SUBDOMAIN = os.getenv("WORKABLE_SUBDOMAIN")
WORKABLE_API_KEY = os.getenv("WORKABLE_API_KEY")
TWILIO_SID = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_TOKEN = os.getenv("TWILIO_AUTH_TOKEN")
TWILIO_FROM = os.getenv("TWILIO_FROM")

# 2. MODELS
class ApplicationModel(Base):
    __tablename__ = "applications"
    id = Column(Integer, primary_key=True, index=True)
    job_shortcode = Column(String)
    candidate_name = Column(String)
    candidate_email = Column(String)
    candidate_phone = Column(String)
    resume_url = Column(String)
    status = Column(String, default="submitted")
    created_at = Column(DateTime, default=datetime.utcnow)

class OTPModel(Base):
    __tablename__ = "otps"
    id = Column(Integer, primary_key=True, index=True)
    phone = Column(String)
    otp_code = Column(String)
    is_verified = Column(Boolean, default=False)

Base.metadata.create_all(bind=engine)

# 3. UTILS
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# 4. API ENDPOINTS

@app.get("/")
def home():
    return {"message": "✅ Backend Running with Twilio Support!"}

# --- SEND OTP ---
@app.post("/send-otp")
async def send_otp(phone: str = Form(...), db=Depends(get_db)):
    # 1. Generate 6 Digit Code
    otp = str(random.randint(100000, 999999))
    
    # 2. Save to DB (Delete old OTPs for this phone)
    db.query(OTPModel).filter(OTPModel.phone == phone).delete()
    new_otp = OTPModel(phone=phone, otp_code=otp)
    db.add(new_otp)
    db.commit()
    
    # 3. Send SMS via Twilio
    try:
        if TWILIO_SID and TWILIO_TOKEN:
            client = Client(TWILIO_SID, TWILIO_TOKEN)
            message = client.messages.create(
                body=f"Your Verification Code is: {otp}",
                from_=TWILIO_FROM,
                to=phone
            )
            return {"success": True, "message": "SMS Sent Successfully!"}
        else:
            return {"success": False, "message": "Twilio Config Missing"}
    except Exception as e:
        print(f"Twilio Error: {e}")
        # Return OTP in response for Demo testing if SMS fails
        return {"success": True, "message": "SMS Failed (Check Logs)", "debug_otp": otp}

# --- VERIFY OTP ---
@app.post("/verify-otp")
async def verify_otp(phone: str = Form(...), otp: str = Form(...), db=Depends(get_db)):
    record = db.query(OTPModel).filter(OTPModel.phone == phone, OTPModel.otp_code == otp).first()
    
    if record:
        record.is_verified = True
        db.commit()
        return {"success": True, "message": "Verified"}
    else:
        return {"success": False, "message": "Invalid OTP"}

# --- JOB LIST ---
@app.get("/jobs")
async def get_jobs():
    if not WORKABLE_SUBDOMAIN or not WORKABLE_API_KEY:
        return {"error": "API Keys missing"}
    
    url = f"https://www.workable.com/spi/v3/accounts/{WORKABLE_SUBDOMAIN}/jobs?state=published"
    headers = {"Authorization": f"Bearer {WORKABLE_API_KEY}", "Accept": "application/json"}
    
    async with httpx.AsyncClient() as client:
        try:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                jobs_list = []
                for job in data.get("jobs", []):
                    jobs_list.append({
                        "shortcode": job.get("shortcode"),
                        "title": job.get("title"),
                        "location": job.get("location", {}).get("city", "Remote"),
                        "type": job.get("employment_type", "Full-time")
                    })
                return {"jobs": jobs_list}
            else:
                return {"jobs": []}
        except Exception as e:
            return {"jobs": [], "error": str(e)}

# --- APPLY (SAVE TO DB) ---
@app.post("/apply")
async def apply(
    job_shortcode: str = Form(...),
    name: str = Form(...),
    email: str = Form(...),
    phone: str = Form(...),
    resume_url: str = Form(...),
    db=Depends(get_db)
):
    # Save Application
    new_app = ApplicationModel(
        job_shortcode=job_shortcode,
        candidate_name=name,
        candidate_email=email,
        candidate_phone=phone,
        resume_url=resume_url,
        status="Under Review"
    )
    db.add(new_app)
    db.commit()
    
    # Optional: Send Confirmation SMS
    try:
        client = Client(TWILIO_SID, TWILIO_TOKEN)
        client.messages.create(
            body=f"Hi {name}, Application Received! We will review shortly.",
            from_=TWILIO_FROM,
            to=phone
        )
    except:
        pass

    return {"success": True, "message": "Saved Permanently!", "id": new_app.id}

# --- MY JOBS ---
@app.get("/myjobs")
def my_jobs(email: str, db=Depends(get_db)):
    apps = db.query(ApplicationModel).filter(ApplicationModel.candidate_email == email).all()
    result = []
    for a in apps:
        result.append({
            "job": a.job_shortcode,
            "date": a.created_at.strftime("%Y-%m-%d"),
            "status": a.status
        })
    return {"applications": result}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)