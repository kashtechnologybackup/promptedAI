(() => {
  const form = document.getElementById('assembly');
  if (!form) return;
  const output = document.getElementById('assembled');
  const status = document.getElementById('assembly-status');
  const steps = Array.from(form.querySelectorAll('.assembly-step'));
  form.addEventListener('input', event => {
    if (event.target !== output && output.value) {
      status.textContent = 'Steps changed. Combine again to update the final text.';
    }
  });
  document.getElementById('merge').onclick = () => {
    const text = steps.map(step => {
      const result = step.querySelector('.saved-answer')?.textContent || '';
      return result.trim() ? result : step.querySelector('.editor').value;
    }).join('\n\n');
    if (text.length > output.maxLength) {
      status.textContent = 'Shorten the steps to fit 100,000 characters before combining.';
      return;
    }
    if (output.value && output.value !== text && !confirm('Replace the combined text with the latest steps?')) return;
    output.value = text;
    status.textContent = 'Combined in project order. Save a draft or a final version to keep your changes.';
    output.focus();
  };
})();
