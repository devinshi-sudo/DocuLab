/**
 * DocuLab v4.1 Image Archive Reading Enhancements (Native ES Module, CSP compliant)
 * Adds: Counter-clockwise 90° rotate & Invert filter for faded microfilms / skewed archival photos.
 */

const $ = (id) => document.getElementById(id);

let _inverted = false;

function syncImageInvert() {
  const img = $("docImage");
  const btn = $("btnInvertImage");
  if (img) {
    img.classList.toggle("dl-img-inverted", _inverted);
  }
  if (btn) {
    btn.classList.toggle("active", _inverted);
    btn.setAttribute("aria-pressed", _inverted ? "true" : "false");
  }
}

function initImageTools() {
  const btnInvert = $("btnInvertImage");
  const btnRotLeft = $("btnRotateLeft");
  const btnRotRight = $("btnRotate");
  const btnReset = $("btnResetView");

  if (btnInvert) {
    btnInvert.addEventListener("click", () => {
      _inverted = !_inverted;
      syncImageInvert();
    });
  }

  // Counter-clockwise 90° = 3 clockwise 90° clicks, reusing existing rotation transform cleanly
  if (btnRotLeft && btnRotRight) {
    btnRotLeft.addEventListener("click", () => {
      btnRotRight.click();
      btnRotRight.click();
      btnRotRight.click();
    });
  }

  if (btnReset) {
    btnReset.addEventListener("click", () => {
      if (_inverted) {
        _inverted = false;
        syncImageInvert();
      }
    });
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initImageTools);
} else {
  initImageTools();
}
