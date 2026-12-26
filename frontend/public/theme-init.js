(function () {
  try {
    var saved = localStorage.getItem('omnitrader-theme');
    var theme = saved === 'light' || saved === 'dark' ? saved : 'dark';
    document.documentElement.dataset.theme = theme;
    document.documentElement.classList.toggle('dark', theme === 'dark');
    document.documentElement.style.colorScheme = theme;
  } catch (e) {
    /* storage unavailable: keep dark default */
  }
})();
