const filter = document.querySelector('#search');
filter?.addEventListener('input', () => {
  for (const row of document.querySelectorAll('#queue tr')) {
    row.hidden = !row.innerText.toLowerCase().includes(filter.value.toLowerCase()) &&
                 !row.textContent.toLowerCase().includes(filter.value.toLowerCase());
  }
});
const pages = document.querySelector('#pages');
const image = document.querySelector('#scan');
function showPage(url, top) {
  document.querySelector('#original').href = url;
  document.querySelectorAll('.observations').forEach((section, index) => {
    section.hidden = index !== pages.selectedIndex;
  });
  image.onload = () => {
    const viewer = image.parentElement;
    viewer.scrollTop = top * image.clientWidth / image.naturalWidth - viewer.clientHeight * 0.38;
  };
  image.src = url;
}
pages?.addEventListener('change', () => showPage(pages.value, 0));
document.querySelectorAll('.source').forEach(link => {
  link.addEventListener('click', event => {
    if (event.ctrlKey || event.metaKey) return;
    event.preventDefault();
    pages.selectedIndex = Number(link.dataset.p);
    document.querySelector('.selected')?.classList.remove('selected');
    link.classList.add('selected');
    showPage(link.href, Number(link.dataset.y));
    if (window.innerWidth < 901) document.querySelector('#evidence').scrollIntoView();
  });
});

const dialog = document.querySelector('dialog');
document.querySelector('#new')?.addEventListener('click', () => dialog.showModal());
document.querySelector('#cancel')?.addEventListener('click', () => dialog.close());
if (document.querySelector('meta[name="poll"]')) {
  setInterval(() => {
    if (!dialog?.open && !filter?.value && !document.querySelector('form :focus')) location.reload();
  }, 4000);
}
