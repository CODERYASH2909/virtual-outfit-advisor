import { apiRequest } from "../api.js";
import { renderSidebar } from "../components/navbar.js";
import { showToast } from "../components/toast.js";
import { getImageUrl } from "../utils.js";

interface WardrobeItem {
  id: number;
  name: string;
  category: string;
  image: string | null;
}

interface TryOnPhoto {
  id: number;
  photo: string;
  processed_photo: string | null;
}

document.addEventListener("DOMContentLoaded", async () => {
  renderSidebar("sidebar-mount", "/pages/tryon.html");

  const photoFileInput = document.getElementById("photo-file-input") as HTMLInputElement;
  const photoFileReplaceInput = document.getElementById("photo-file-input-replace") as HTMLInputElement;
  
  const photoUploadContainer = document.getElementById("photo-upload-container")!;
  const photoDisplayContainer = document.getElementById("photo-display-container")!;
  const photoCurrentImg = document.getElementById("photo-current-img") as HTMLImageElement;
  
  const wardrobeItemsGrid = document.getElementById("wardrobe-items-grid")!;
  
  const tryonPlaceholder = document.getElementById("tryon-placeholder")!;
  const tryonLoading = document.getElementById("tryon-loading")!;
  const tryonResultImg = document.getElementById("tryon-result-img") as HTMLImageElement;
  const tryonActions = document.getElementById("tryon-actions")!;
  const retryBtn = document.getElementById("retry-btn") as HTMLButtonElement;
  const tryonStatus = document.getElementById("tryon-status")!;
  const tryonAlert = document.getElementById("tryon-alert")!;

  let currentPhoto: TryOnPhoto | null = null;
  let selectedGarmentId: number | null = null;

  async function loadCurrentPhoto() {
    const res = await apiRequest<TryOnPhoto>("/tryon/photo/");
    if (res.ok && res.data && res.data.photo) {
      currentPhoto = res.data;
      const displayUrl = res.data.processed_photo || res.data.photo;
      const photoSrc = getImageUrl(displayUrl) || "";
      photoCurrentImg.src = photoSrc ? `${photoSrc}?v=${Date.now()}` : "";
      photoUploadContainer.classList.add("hidden");
      photoDisplayContainer.classList.remove("hidden");
    } else {
      photoUploadContainer.classList.remove("hidden");
      photoDisplayContainer.classList.add("hidden");
    }
  }

  async function uploadPhoto(file: File) {
    const formData = new FormData();
    formData.append("photo", file);
    
    photoUploadContainer.classList.add("opacity-50", "pointer-events-none");
    showToast("Uploading photo...");

    const res = await apiRequest<TryOnPhoto>("/tryon/photo/", {
      method: "POST",
      body: formData,
      isFormData: true,
    });

    photoUploadContainer.classList.remove("opacity-50", "pointer-events-none");

    if (res.ok) {
      showToast("Photo saved successfully!", "success");
      // Clear previous preview so a stale result for the old person never stays visible
      tryonResultImg.src = "";
      tryonResultImg.classList.add("hidden");
      tryonActions.classList.add("hidden");
      tryonPlaceholder.classList.remove("hidden");
      tryonStatus.textContent = "Waiting for selection";
      await loadCurrentPhoto();
    } else {
      showToast((res.data as any).detail || "Failed to upload photo.", "error");
    }
  }

  photoFileInput.addEventListener("change", (e) => {
    if (photoFileInput.files && photoFileInput.files[0]) {
      uploadPhoto(photoFileInput.files[0]);
    }
  });

  photoFileReplaceInput.addEventListener("change", (e) => {
    if (photoFileReplaceInput.files && photoFileReplaceInput.files[0]) {
      uploadPhoto(photoFileReplaceInput.files[0]);
    }
  });

  async function loadWardrobe() {
    const res = await apiRequest<{ results: WardrobeItem[] }>("/wardrobe/items/");
    if (res.ok && res.data && res.data.results) {
      const items = res.data.results.filter(item => item.image); // Only items with images
      wardrobeItemsGrid.innerHTML = "";
      
      if (items.length === 0) {
          wardrobeItemsGrid.innerHTML = `<p class="text-sm text-gray-500 col-span-full py-4 text-center">No compatible wardrobe items found. Please upload items with images first.</p>`;
          return;
      }
      
      items.forEach(item => {
        const div = document.createElement("div");
        div.className = "rounded-lg border border-gray-100 bg-white p-2 shadow-sm cursor-pointer hover:border-voa-500 hover:shadow-md transition-all text-center";
        const garmentImgSrc = getImageUrl(item.image) || "";
        div.innerHTML = `
            <div class="h-24 w-full bg-slate-50 flex items-center justify-center rounded mb-2 overflow-hidden">
                <img src="${garmentImgSrc}" class="h-full object-contain" alt="${item.name}" />
            </div>
            <p class="text-xs font-semibold text-ink-900 truncate" title="${item.name}">${item.name}</p>
            <p class="text-[10px] text-gray-400 capitalize">${item.category}</p>
            <button class="mt-2 btn-primary !px-2 !py-1 text-[10px] w-full" data-id="${item.id}">Try On</button>
        `;
        
        const btn = div.querySelector("button")!;
        btn.addEventListener("click", (e) => {
            e.stopPropagation();
            startVirtualTryOn(item.id, item.name);
        });
        
        wardrobeItemsGrid.appendChild(div);
      });
    } else {
        wardrobeItemsGrid.innerHTML = `<p class="text-sm text-red-500 col-span-full">Failed to load wardrobe items.</p>`;
    }
  }
  
  function showTryOnAlert(msg: string, isError: boolean = false) {
      tryonAlert.textContent = msg;
      tryonAlert.className = `mb-4 p-3 rounded-lg text-sm text-center ${isError ? 'bg-red-50 text-red-600 border border-red-100' : 'bg-voa-50 text-voa-800 border border-voa-100'}`;
      tryonAlert.classList.remove("hidden");
  }

  async function startVirtualTryOn(itemId: number, itemName: string) {
      if (!currentPhoto) {
          showToast("Please upload a full-body photo first.", "error");
          showTryOnAlert("Please upload a full-body photo first.", true);
          return;
      }
      
      selectedGarmentId = itemId;
      tryonPlaceholder.classList.add("hidden");
      tryonResultImg.classList.add("hidden");
      tryonActions.classList.add("hidden");
      tryonAlert.classList.add("hidden");
      tryonLoading.classList.remove("hidden");
      tryonStatus.textContent = `Processing ${itemName}...`;
      
      const res = await apiRequest<any>("/tryon/generate/", {
          method: "POST",
          body: { wardrobe_item_id: itemId }
      });
      
      tryonLoading.classList.add("hidden");
      
      if (res.ok && res.data && res.data.success) {
          const resultSrc = getImageUrl(res.data.result.result_image) || res.data.result.result_image;
          tryonResultImg.src = `${resultSrc}?v=${res.data.result.id || Date.now()}`;
          tryonResultImg.classList.remove("hidden");
          tryonActions.classList.remove("hidden");
          tryonStatus.textContent = "Complete";
          showToast("Virtual Try-On successful!", "success");
      } else {
          tryonPlaceholder.classList.remove("hidden");
          tryonStatus.textContent = "Failed";
          showTryOnAlert(res.data?.message || "Failed to generate virtual try-on.", true);
      }
  }
  
  retryBtn.addEventListener("click", () => {
      tryonResultImg.classList.add("hidden");
      tryonActions.classList.add("hidden");
      tryonPlaceholder.classList.remove("hidden");
      tryonStatus.textContent = "Waiting for selection";
  });

  // Init
  loadCurrentPhoto();
  loadWardrobe();
});
