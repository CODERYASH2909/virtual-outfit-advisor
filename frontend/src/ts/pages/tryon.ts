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
  let selectedTopId: number | null = null;
  let selectedBottomId: number | null = null;
  let selectedTopName: string = "";
  let selectedBottomName: string = "";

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

        // Determine if item is top or bottom
        const isTop = ["top", "shirt", "t-shirt", "hoodie", "sweater", "jacket", "blazer", "outerwear"].includes(item.category.toLowerCase());
        const isBottom = ["bottom", "jeans", "pants", "shorts", "skirt"].includes(item.category.toLowerCase());

        let buttonHtml = "";
        if (isTop) {
          buttonHtml = `
            <button class="mt-2 btn-secondary !px-2 !py-1 text-[10px] w-full add-top-btn" data-id="${item.id}" data-name="${item.name}">Add Top</button>
          `;
        } else if (isBottom) {
          buttonHtml = `
            <button class="mt-2 btn-secondary !px-2 !py-1 text-[10px] w-full add-bottom-btn" data-id="${item.id}" data-name="${item.name}">Add Bottom</button>
          `;
        } else {
          buttonHtml = `
            <button class="mt-2 btn-primary !px-2 !py-1 text-[10px] w-full try-on-btn" data-id="${item.id}">Try On</button>
          `;
        }

        div.innerHTML = `
            <div class="h-24 w-full bg-slate-50 flex items-center justify-center rounded mb-2 overflow-hidden">
                <img src="${garmentImgSrc}" class="h-full object-contain" alt="${item.name}" />
            </div>
            <p class="text-xs font-semibold text-ink-900 truncate" title="${item.name}">${item.name}</p>
            <p class="text-[10px] text-gray-400 capitalize">${item.category}</p>
            ${buttonHtml}
        `;

        if (isTop) {
          const btn = div.querySelector(".add-top-btn") as HTMLButtonElement;
          btn.addEventListener("click", (e) => {
              e.stopPropagation();
              selectedTopId = item.id;
              selectedTopName = item.name;
              syncGarmentSelectionButtons();
              updateTryOnButton();
          });
        } else if (isBottom) {
          const btn = div.querySelector(".add-bottom-btn") as HTMLButtonElement;
          btn.addEventListener("click", (e) => {
              e.stopPropagation();
              selectedBottomId = item.id;
              selectedBottomName = item.name;
              syncGarmentSelectionButtons();
              updateTryOnButton();
          });
        } else {
          const btn = div.querySelector(".try-on-btn") as HTMLButtonElement;
          btn.addEventListener("click", (e) => {
              e.stopPropagation();
              startVirtualTryOn(item.id, item.name);
          });
        }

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

  function syncGarmentSelectionButtons() {
      wardrobeItemsGrid.querySelectorAll<HTMLButtonElement>(".add-top-btn").forEach((btn) => {
          const isSelected = Number(btn.dataset.id) === selectedTopId;
          btn.textContent = isSelected ? "✓ Top Added" : "Add Top";
          btn.classList.toggle("btn-primary", isSelected);
          btn.classList.toggle("btn-secondary", !isSelected);
      });

      wardrobeItemsGrid.querySelectorAll<HTMLButtonElement>(".add-bottom-btn").forEach((btn) => {
          const isSelected = Number(btn.dataset.id) === selectedBottomId;
          btn.textContent = isSelected ? "✓ Bottom Added" : "Add Bottom";
          btn.classList.toggle("btn-primary", isSelected);
          btn.classList.toggle("btn-secondary", !isSelected);
      });
  }

  function updateTryOnButton() {
      const tryonControls = document.getElementById("tryon-controls");
      if (!tryonControls) return;

      let controlsHtml = "";
      if (selectedTopId || selectedBottomId) {
          controlsHtml = `
            <div class="space-y-2">
              <button id="start-tryon-btn" class="w-full btn-primary">Try On Selected Outfit</button>
              <div class="flex gap-2">
                ${selectedTopId ? `<button id="remove-top-btn" class="flex-1 btn-secondary !py-1 text-xs">Remove Top</button>` : ''}
                ${selectedBottomId ? `<button id="remove-bottom-btn" class="flex-1 btn-secondary !py-1 text-xs">Remove Bottom</button>` : ''}
              </div>
            </div>
          `;
      } else {
          controlsHtml = `<p class="text-sm text-gray-500 text-center">Select a top and/or bottom to try on</p>`;
      }

      tryonControls.innerHTML = controlsHtml;

      // Attach event listeners
      const startBtn = document.getElementById("start-tryon-btn");
      if (startBtn) {
          startBtn.addEventListener("click", () => startMultiGarmentTryOn());
      }

      const removeTopBtn = document.getElementById("remove-top-btn");
      if (removeTopBtn) {
          removeTopBtn.addEventListener("click", () => {
              selectedTopId = null;
              selectedTopName = "";
              syncGarmentSelectionButtons();
              updateTryOnButton();
          });
      }

      const removeBottomBtn = document.getElementById("remove-bottom-btn");
      if (removeBottomBtn) {
          removeBottomBtn.addEventListener("click", () => {
              selectedBottomId = null;
              selectedBottomName = "";
              syncGarmentSelectionButtons();
              updateTryOnButton();
          });
      }
  }

  async function startMultiGarmentTryOn() {
      if (!currentPhoto) {
          showToast("Please upload a full-body photo first.", "error");
          showTryOnAlert("Please upload a full-body photo first.", true);
          return;
      }

      if (!selectedTopId && !selectedBottomId) {
          showToast("Please select at least one garment.", "error");
          return;
      }

      const itemIds: number[] = [];
      if (selectedTopId) itemIds.push(selectedTopId);
      if (selectedBottomId) itemIds.push(selectedBottomId);

      const names = [];
      if (selectedTopId && selectedTopName) names.push(selectedTopName);
      if (selectedBottomId && selectedBottomName) names.push(selectedBottomName);

      tryonPlaceholder.classList.add("hidden");
      tryonResultImg.classList.add("hidden");
      tryonActions.classList.add("hidden");
      tryonAlert.classList.add("hidden");
      tryonLoading.classList.remove("hidden");
      tryonStatus.textContent = `Processing ${names.join(" and ")}...`;

      const res = await apiRequest<any>("/tryon/generate/", {
          method: "POST",
          body: { wardrobe_item_ids: itemIds }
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

  // Initialize try-on controls
  const tryonControls = document.getElementById("tryon-controls");
  if (tryonControls) {
      updateTryOnButton();
  }

  // Init
  loadCurrentPhoto();
  loadWardrobe();
});
