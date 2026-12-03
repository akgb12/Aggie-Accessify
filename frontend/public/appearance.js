// The look saved in this browser, set before the page paints so a dark choice never flashes
// white. The app applies the account's saved choice once the person is known.
;(function () {
  try {
    var saved = JSON.parse(localStorage.getItem('aggie-accessify-appearance') || 'null') || {}
    var root = document.documentElement
    var media = function (query) {
      return window.matchMedia && window.matchMedia(query).matches
    }
    var dark = saved.theme === 'dark' || ((saved.theme || 'system') === 'system' && media('(prefers-color-scheme: dark)'))
    var more = saved.contrast === 'more' || ((saved.contrast || 'system') === 'system' && media('(prefers-contrast: more)'))
    if (dark) root.classList.add('dark')
    if (more) root.classList.add('contrast-more')
    if (saved.text_size === 'large' || saved.text_size === 'larger') root.dataset.textSize = saved.text_size
  } catch (error) {
    // Nothing saved, or storage blocked: the app sets the look once it starts
  }
})()
