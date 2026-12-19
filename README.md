# Virtual Fashion Assistant (VOA)

A **production-ready AI-powered web application** that helps users build a **Digital Wardrobe**, receive **personalized outfit recommendations**, and generate **smart travel packing suggestions** based on wardrobe contents, weather conditions, body attributes, and personal preferences.

The application combines **Computer Vision**, **Machine Learning**, **Recommendation Algorithms**, and **Weather Intelligence** to provide an intelligent fashion assistant.

---

# 🚀 Tech Stack

| Layer | Technology |
|--------|------------|
| **Frontend** | HTML5, CSS3, TypeScript, Tailwind CSS |
| **Backend** | Python (3.10 - 3.14), Django 5.x, Django REST Framework |
| **Database** | PostgreSQL / SQLite |
| **Computer Vision** | YOLOv8 (Ultralytics), OpenCV, MediaPipe |
| **Virtual Try-On (VTON)** | PyTorch, Torchvision, IDM-VTON / CatVTON, Gradio Client, Rembg (U2-Net), ONNX Runtime |
| **Machine Learning** | Scikit-learn, Random Forest |
| **Recommendation Algorithms** | Content-Based Filtering, Cosine Similarity |
| **Weather API** | OpenWeatherMap |
| **Deployment** | Docker, Docker Compose, Gunicorn, WhiteNoise, Nginx |

---

# 📁 Project Structure

```text
voa/
│
├── backend/
│   ├── voa_backend/
│   ├── accounts/
│   ├── wardrobe/
│   ├── recommendations/
│   ├── travel/
│   ├── ai_engine/
│   │   ├── clothing_detection/
│   │   ├── body_detection/
│   │   ├── color_detection/
│   │   ├── recommendation_engine/
│   │   └── utils/
│   ├── favorites/
│   ├── core/
│   ├── manage.py
│   ├── requirements.txt
│   ├── Dockerfile
│   └── .env.example
│
├── frontend/
│   ├── index.html
│   ├── pages/
│   ├── src/
│   ├── public/
│   ├── package.json
│   ├── Dockerfile
│   └── nginx.conf
│
├── docker-compose.yml
└── README.md
```

---

# ✨ Features

## 🔐 Authentication

- User Registration
- Secure Login (JWT Authentication)
- Forgot Password
- Reset Password
- User Profile Management

---

## 👕 Digital Wardrobe

- Upload Clothing Images
- Organize Wardrobe
- Edit & Delete Clothing
- Search & Filter
- Clothing Categories
- Favorites
- Wardrobe Statistics

---

## 🤖 AI Clothing Detection

Automatically detects clothing items from uploaded images.

### Algorithms

- YOLOv8

### Capabilities

- Clothing Detection
- Clothing Classification
- Multiple Item Detection
- Background Separation

---

## 🎨 Color Detection

Automatically identifies dominant clothing colors.

### Algorithm

- OpenCV

### Capabilities

- Dominant Color Detection
- Multiple Color Detection
- Color Classification
- Color Palette Generation

---

## 🧍 Body Detection

Detects body landmarks and proportions.

### Algorithm

- MediaPipe

### Capabilities

- Body Landmark Detection
- Body Alignment
- Clothing Position Analysis

---

##  Intelligent Outfit Recommendation

Generates personalized outfit recommendations based on:

- Wardrobe Items
- Occasion
- Weather
- Season
- Favorite Colors
- Clothing Compatibility
- User Preferences
- Recommendation History

### Algorithms

- Content-Based Filtering
- Cosine Similarity
- Random Forest

---

## 🌦 Weather Intelligence

Provides live weather information.

### Weather Data

- Temperature
- Humidity
- Wind Speed
- Rain Forecast
- UV Index

### API

- OpenWeatherMap

---

## ✈️ Travel Planner

Generates intelligent packing recommendations.

### Features

- Destination Weather
- Smart Packing Checklist
- Outfit Suggestions
- Missing Clothing Detection
- Packing Summary

---

## ❤️ Favorites

- Save Outfits
- Save Recommendations
- Favorite Clothing

---

## 📜 Recommendation History

- Previous Recommendations
- Weather History
- Outfit Analytics

---

## 👕 Virtual Try-On (VTON)

The **Virtual Fashion Assistant** provides an **AI-powered image-based Virtual Try-On (VTON)** feature that allows users to upload a single full-body photograph and realistically visualize selected clothing items from their existing digital wardrobe.

> [!IMPORTANT]
> **Implementation Note:** The current feature is an **Image-based Virtual Try-On** system and **NOT Real-time 3D AR**. It processes 2D photographic inputs to generate high-fidelity composite try-on imagery.

---

### 🧩 VTON Technology Stack

The Virtual Try-On subsystem uses the following genuine components:

- **Diffusion / Attention Model:** [IDM-VTON](https://github.com/yisol/IDM-VTON) (*Improving Diffusion Models for Authentic Virtual Try-on*) with [CatVTON](https://github.com/Zheng-Chong/CatVTON) cross-attention compatibility.
- **Deep Learning Framework:** PyTorch (`torch>=2.1.0`), Torchvision (`torchvision>=0.16.0`).
- **Inference Integration:** `gradio_client` (connecting to scalable IDM-VTON endpoints) + local deterministic avatar compositing engine.
- **Garment Isolation & Segmentation:** YOLOv8n (`ultralytics`) for bounding box detection + `rembg` (U2-Net / BirefNet) / `onnxruntime` for foreground alpha matte extraction.
- **Image Processing & Compositing:** Pillow (PIL) and OpenCV (`opencv-python`).
- **API & Backend Layer:** Django REST Framework with secure JWT authentication and isolated media storage.

---

### ⚙️ System Requirements

| Specification | Minimum Development Environment | Recommended VTON Production Environment |
|---|---|---|
| **Operating System** | Windows 10/11, Ubuntu 20.04+, macOS | Ubuntu 22.04 LTS or Linux container |
| **Python Version** | Python 3.10 – 3.14 | Python 3.10 – 3.12 |
| **System RAM** | 8 GB | 16 GB – 32 GB |
| **GPU / VRAM** | CPU only (supported via Gradio API & local compositing fallback) | NVIDIA GPU with 16 GB+ VRAM (e.g. RTX 3090, RTX 4090, A10G, A100) |
| **CUDA Version** | N/A (CPU Mode) | CUDA 11.8 or CUDA 12.1+ with cuDNN |
| **Disk Space** | 5 GB free disk space | 25 GB free disk space (for local diffusion weights) |

> [!NOTE]
> If running without a dedicated NVIDIA GPU, VTON utilizes cloud/API acceleration with local deterministic fallback. Local diffusion inference on CPU is significantly slower.

---

### 🚀 Installation & Environment Setup

#### 1. Clone the Repository
```bash
git clone https://github.com/CODERYASH2909/virtual-outfit-advisor.git
cd virtual-outfit-advisor
```

#### 2. Create and Activate Virtual Environment
**Windows (PowerShell):**
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

**Linux / macOS:**
```bash
python3 -m venv venv
source venv/bin/activate
```

#### 3. Install Backend & VTON Dependencies
```bash
cd backend
pip install --upgrade pip
pip install -r requirements.txt
```

#### 4. Verify PyTorch and Hardware Environment
```bash
python -c "import torch; print('PyTorch:', torch.__version__); print('CUDA Available:', torch.cuda.is_available())"
```

#### 5. Configure Environment Variables
Copy `.env.example` to `.env` in `backend/`:
```bash
cp .env.example .env
```
Ensure key settings are configured:
```ini
DJANGO_DEBUG=True
SECRET_KEY=your-secure-secret-key
DATABASE_ENGINE=sqlite
HUGGINGFACE_TOKEN=your_huggingface_api_token_if_available
CLOTHING_DETECTION_CONFIDENCE=0.25
```

#### 6. Run Database Migrations
```bash
python manage.py migrate
```

#### 7. Start the Services
**Backend Server:**
```bash
python manage.py runserver
```

**Frontend Client:**
```bash
cd ../frontend
npm install
npm run dev
```

---

### 📦 Model Checkpoints & Storage

- **Selected Model:** IDM-VTON (`yisol/IDM-VTON`)
- **Model Checkpoints Repository:** [Hugging Face: yisol/IDM-VTON](https://huggingface.co/yisol/IDM-VTON)
- **Local Storage Path (for standalone local weights):** `backend/models/idm_vton/` or `~/.cache/huggingface/hub/`
- **Garment Isolation Model:** `yolov8n.pt` / `best.pt` stored in `backend/ai_engine/clothing_detection/weights/`
- **Background Removal Model:** U2-Net / BirefNet ONNX cached in `~/.rembg/models/`
- **Authentication:** Standard public endpoints do not require authentication; a free Hugging Face User Access Token (`HUGGINGFACE_TOKEN`) can be added in `.env` to avoid rate limitations on high-demand spaces.
- **Git Tracking:** All heavy model weights (`*.pt`, `*.pth`, `*.bin`, `*.onnx`, `*.safetensors`) are ignored in `.gitignore` and must not be committed to version control.

---

### 🔄 VTON Data Flow & Architecture

```text
       User Full-Body Photo (Saved Once)
                     │
                     ▼
         [ VTON Preprocessing ]
   (Resolution normalize 768x1024,
    center alignment, body continuity)
                     │
                     ├────────────────────────┐
                     ▼                        ▼
       Existing Wardrobe Item        Base Avatar Profile
    (Canonical Image Preserved)               │
                     │                        │
                     ▼                        │
          [ Garment Information ]             │
    (Category: Upper, Lower, Dress)          │
                     │                        │
                     └───────────┬────────────┘
                                 ▼
                   [ VTON Engine / IDM-VTON ]
             (Gradio API with Deterministic Fallback)
                                 │
                                 ▼
                     [ Generated Try-On Image ]
                                 │
                                 ▼
                     Django Media Storage
                 (media/tryon_results/...)
```

---

### 📸 Full-Body Photo Requirements

For optimal try-on realism and accurate garment placement:
- **Full Body Visible:** Head-to-toe visibility without cropping feet or shoulders.
- **Pose:** Upright, facing forward, natural standing posture with arms slightly away from the torso.
- **Lighting:** Even, clear indoor or daylight illumination.
- **Clothing in Photo:** Form-fitting or neutral clothing (e.g. simple t-shirt and jeans) yields best warping.
- **Background:** Relatively plain, uncluttered background.
- **Format:** JPG, JPEG, PNG, or WebP (minimum 200x200px, maximum 10MB).
- **Profile Reuse:** The full-body image is saved once as the user's **Try-On Profile** and automatically reused for all subsequent outfit tests. Users do not need to re-upload photos for every garment.

---

### 👗 Digital Wardrobe Integration

- **Existing Wardrobe Preservation:** The digital wardrobe remains the single canonical source of truth. VTON **never** deletes, overwrites, or alters original wardrobe images.
- **YOLO Garment Isolation:**
  - When YOLO detection succeeds on garment upload: A clean isolated transparent PNG is stored and used for optimal overlay.
  - When YOLO detection is bypassed or inconclusive: The original uploaded garment photo is safely preserved and fed directly into the pipeline.
- **Separation of Concerns:** YOLOv8 handles wardrobe garment detection and cataloging; human parsing and try-on synthesis are handled exclusively by the VTON pipeline.

---

### 📱 How to Use Virtual Try-On (User Flow)

1. **Log in** to your Virtual Fashion Assistant account.
2. Navigate to **Virtual Try-On** in the navigation bar.
3. **Upload a full-body photo** to create your permanent Try-On Profile.
4. Navigate to **My Wardrobe**.
5. Select any supported garment (Tops, Bottoms, Dresses, Outerwear).
6. Click **Try On** on the wardrobe card or recommendation view.
7. The system processes the garment onto your Try-On avatar.
8. **View and compare** the generated try-on result in the preview canvas.
9. Try other garments or full outfit combinations seamlessly.

---

### 🔌 Virtual Try-On API Reference

#### 1. Manage Try-On Profile Photo
- **Endpoint:** `GET /api/tryon/photo/`
  - **Auth:** Bearer JWT Token
  - **Response:** `200 OK` `{ "id": 1, "photo": "/media/...", "processed_photo": "/media/...", "created_at": "..." }`
- **Endpoint:** `POST /api/tryon/photo/`
  - **Auth:** Bearer JWT Token
  - **Content-Type:** `multipart/form-data`
  - **Body:** `photo=<file>`
  - **Response:** `201 Created`
- **Endpoint:** `DELETE /api/tryon/photo/`
  - **Auth:** Bearer JWT Token
  - **Response:** `204 No Content`

#### 2. Generate Try-On
- **Endpoint:** `POST /api/tryon/generate/`
  - **Auth:** Bearer JWT Token
  - **Content-Type:** `application/json`
  - **Body (Single Item):** `{ "wardrobe_item_id": 12 }`
  - **Body (Full Outfit Recommendation):** `{ "recommendation_id": 4 }`
  - **Response:** `201 Created`
    ```json
    {
      "success": true,
      "result": {
        "id": 8,
        "result_image": "/media/tryon_results/tryon_avatar_abcd1234ef.png",
        "created_at": "2026-09-01T10:30:00Z"
      },
      "items_processed": [
        { "name": "Navy Cotton Shirt", "category": "top", "cloth_type": "upper", "status": "applied" }
      ]
    }
    ```

#### 3. List Past Try-On Results
- **Endpoint:** `GET /api/tryon/results/`
  - **Auth:** Bearer JWT Token
  - **Response:** `200 OK` `[ { "id": 8, "result_image": "/media/...", "created_at": "..." } ]`

---

### 🛠 Troubleshooting

| Issue | Cause | Solution |
|---|---|---|
| **ModuleNotFoundError: gradio_client / rembg** | Packages not installed in active environment | Activate project venv (`.\venv\Scripts\Activate.ps1`) and run `pip install -r requirements.txt`. |
| **CUDA Not Detected (`torch.cuda.is_available() == False`)** | PyTorch installed without CUDA or no NVIDIA GPU | Expected on CPU systems. The project runs seamlessly in CPU/API mode. For local GPU acceleration, install CUDA-enabled PyTorch: `pip install torch torchvision --index-url https://download.pytorch.org/whl/cu121`. |
| **Model Checkpoint / API Timeout** | Hugging Face space cold start or rate limit | Set `HUGGINGFACE_TOKEN` in `.env`. The system automatically falls back to deterministic compositing if the external API is unreachable. |
| **Garment Isolation Inconclusive** | Unusual photo angle or complex background | The wardrobe fix ensures the original image is preserved and remains usable for try-on without failing. |
| **Photo Upload Rejected** | File exceeds 10MB or unsupported format | Use standard JPG, PNG, or WebP images under 10MB. |

---

### 📜 License & Model Attribution

- **Virtual Fashion Assistant Codebase:** Open-source for educational and commercial purposes.
- **IDM-VTON:** Developed by Yisol et al. ([IDM-VTON GitHub](https://github.com/yisol/IDM-VTON)). Licensed under academic research and open-source terms.
- **CatVTON:** Developed by Zheng-Chong et al. ([CatVTON GitHub](https://github.com/Zheng-Chong/CatVTON)).
- **YOLOv8:** Developed by Ultralytics ([Ultralytics GitHub](https://github.com/ultralytics/ultralytics), AGPL-3.0 / Enterprise license).
- **Rembg / U2-Net:** Developed by Daniel Gatis ([Rembg GitHub](https://github.com/danielgatis/rembg), MIT License).

---

## 📊 Dashboard

- Wardrobe Statistics
- Recommendation Summary
- Recent Activity
- Favorite Outfits

---

# 🧠 Algorithms Used

| Module | Algorithm / Technology |
|----------|------------------------|
| Clothing Detection | YOLOv8 |
| Color Detection | OpenCV |
| Body Detection | MediaPipe |
| Feature Extraction | Computer Vision |
| Outfit Recommendation | Content-Based Filtering |
| Similarity Matching | Cosine Similarity |
| Outfit Ranking | Random Forest |
| Weather Forecast | OpenWeatherMap API |
| Virtual Try-On | IDM-VTON, CatVTON, PyTorch, Rembg, ONNX Runtime |

---

# 🔌 API Overview

| Endpoint | Method | Description |
|-----------|--------|-------------|
| `/auth/register/` | POST | Register User |
| `/auth/login/` | POST | User Login |
| `/auth/profile/` | GET / PATCH | User Profile |
| `/wardrobe/items/` | GET / POST | Manage Wardrobe |
| `/recommendations/generate/` | POST | Generate Recommendation |
| `/recommendations/history/` | GET | Recommendation History |
| `/travel/plans/` | GET / POST | Travel Planner |
| `/favorites/` | GET / POST | Favorite Outfits |
| `/api/tryon/photo/` | GET / POST / DELETE | Manage Try-On Photo |
| `/api/tryon/generate/` | POST | Generate Try-On |
| `/api/tryon/results/` | GET | Try-On Results |

---

# 🔒 Security

- JWT Authentication
- Password Encryption
- Secure File Upload
- Role-Based Authorization
- User Data Isolation
- Input Validation
- CORS Protection

---

# 🏗 System Architecture

```text
                  User
                    │
                    ▼ (Full-Body Photo / Garment ID)
          Frontend (TypeScript)
                    │
                    ▼
        Django REST Framework API
                    │
     ┌──────────────┼──────────────┐
     │              │              │
     ▼              ▼              ▼
 AI Engine      PostgreSQL    Weather API
     │                              │
     ├──────────────┬───────────────┘
     │              ▼
     │  Outfit Recommendation Engine
     │              │
     ▼              ▼
VTON Preprocessing  Personalized Suggestions
     │
     ▼
Person + Garment
     │
     ▼
IDM-VTON Model (Gradio)
     │
     ▼
Generated Try-On Image
     │
     ▼
Django Media Storage
```

---

# 🎯 Design Principles

- Modular Architecture
- Clean Code
- RESTful APIs
- Scalable Project Structure
- AI-Powered Recommendation Engine
- Weather-Aware Decision Making
- Secure Authentication
- Responsive User Interface
- High Maintainability

---

# 🚀 Future Enhancements

- Real-time AR Avatar Fitting
- Fashion Trend Prediction
- Mobile Application
- Smart Notifications
- Multi-language Support

---

## ⭐ If you like this project, don't forget to star the repository!

