/* fermPlot theme default = system. Include once (defer ok):
   <script src="tokens/theme-default.js"></script>
   Adds/removes .dark on <html> from prefers-color-scheme unless .light/.dark was set explicitly. */
(function(){var r=document.documentElement;if(r.classList.contains('light')||r.classList.contains('dark'))return;var m=matchMedia('(prefers-color-scheme: dark)');function a(){r.classList.toggle('dark',m.matches)}a();m.addEventListener('change',a)})();
