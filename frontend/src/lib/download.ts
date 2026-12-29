/** Hand data to the browser as a file download. */
export function saveJson(filename: string, data: unknown): void {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.style.display = 'none';
  document.body.appendChild(a);
  a.click();
  a.remove();
  // The download has been handed over by now; free the copy the page was holding.
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
