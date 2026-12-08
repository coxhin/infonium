// Built by `make agent` from web/src/pageagent and what it imports; do not edit.
(function() {
	// src/pagemessages.ts
	var HELLO = "infonium-page-hello";
	// src/pageagent/agent.ts
	var PAGE_ATTRIBUTE = "data-infonium-page";
	var ANY_ORIGIN = "*";
	var hello = {
		kind: HELLO,
		item: document.documentElement.getAttribute(PAGE_ATTRIBUTE)
	};
	parent.postMessage(hello, ANY_ORIGIN);
})();
