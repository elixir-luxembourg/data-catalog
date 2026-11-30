// "Export record metadata" dialog: the button opens it instead of downloading
// the DATS file directly, and the download link follows the chosen model and format.
(function () {
    const dialog = document.getElementById('export-modal');
    const openLink = document.getElementById('open-export-modal');
    const download = document.getElementById('export-download');
    if (!dialog || !openLink || !download || typeof dialog.showModal !== 'function') return;

    const baseUrl = dialog.dataset.exportUrl;
    const modelInputs = Array.from(dialog.querySelectorAll('input[name="model"]'));

    function selectedModel() {
        const checked = modelInputs.find((input) => input.checked);
        return checked || modelInputs[0];
    }

    function selectedFormat(modelInput) {
        const checked = dialog.querySelector(`input[name="format-${modelInput.value}"]:checked`);
        return checked ? checked.value : modelInput.dataset.defaultFormat;
    }

    function update() {
        const model = selectedModel();
        dialog.querySelectorAll('[data-export-formats]').forEach((element) => {
            element.hidden = element.dataset.exportFormats !== model.value;
        });
        const params = new URLSearchParams({ model: model.value, format: selectedFormat(model) });
        download.href = `${baseUrl}?${params.toString()}`;
    }

    modelInputs.forEach((input) => {
        input.addEventListener('change', () => {
            // a model change brings back that model's default format
            const defaultFormat = dialog.querySelector(
                `input[name="format-${input.value}"][value="${input.dataset.defaultFormat}"]`
            );
            if (defaultFormat) defaultFormat.checked = true;
            update();
        });
    });
    dialog.querySelectorAll('input[name^="format-"]').forEach((input) => {
        input.addEventListener('change', update);
    });

    openLink.addEventListener('click', (event) => {
        event.preventDefault();
        update();
        dialog.showModal();
        selectedModel().focus();
    });
    dialog.querySelectorAll('[data-export-close]').forEach((button) => {
        button.addEventListener('click', () => dialog.close());
    });
    // a click on the backdrop closes the dialog
    dialog.addEventListener('click', (event) => {
        if (event.target === dialog) dialog.close();
    });
    download.addEventListener('click', () => {
        // let the download start before closing
        setTimeout(() => dialog.close(), 0);
    });
    dialog.addEventListener('close', () => openLink.focus());
})();
