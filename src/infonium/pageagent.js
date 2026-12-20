// Built by `make agent` from web/src/pageagent and what it imports; do not edit.
(function() {
	// src/hearing.ts
	var READER_INPUT = [
		"wheel",
		"touchmove",
		"keydown",
		"pointerdown"
	];
	var COMPOSING_KEY_CODE = 229;
	function dismissesPreview(event) {
		return event.key === "Escape" && !event.defaultPrevented && !event.isComposing && event.keyCode !== COMPOSING_KEY_CODE;
	}
	// src/pagemessages.ts
	var HELLO = "infonium-page-hello";
	var STATE_PARTS = [
		"app",
		"document",
		"writing",
		"highlights",
		"pointed",
		"view"
	];
	var TO_PAGE = {
		state: "state",
		zoom: "zoom",
		stand: "stand",
		putBack: "put-back",
		stood: "stood",
		unselect: "unselect",
		watchPointer: "watch-pointer",
		moved: "moved"
	};
	var TO_READER = {
		shown: "shown",
		lost: "lost",
		selected: "selected",
		unselected: "unselected",
		pressed: "pressed",
		entered: "entered",
		dismissPreview: "dismiss-preview",
		input: "input",
		standing: "standing",
		unfollowed: "unfollowed",
		left: "left"
	};
	function isFields(value) {
		return typeof value === "object" && value !== null && !Array.isArray(value);
	}
	function isCount(value) {
		return Number.isSafeInteger(value) && value >= 0;
	}
	function isMeasure(value) {
		return typeof value === "number" && Number.isFinite(value);
	}
	function isAnswer(data) {
		return isFields(data) && data.kind === "infonium-page-answer";
	}
	var PART_SHAPES = {
		app: (part) => isFields(part) && typeof part.origin === "string" && isFields(part.glows),
		document: (part) => isFields(part) && Array.isArray(part.blocks) && Array.isArray(part.placed),
		writing: (part) => isFields(part) && Array.isArray(part.translation),
		highlights: (part) => isFields(part) && Array.isArray(part.marked),
		pointed: (part) => part === null || isFields(part) && Array.isArray(part.spans),
		view: (part) => isFields(part) && typeof part.onShow === "boolean" && isFields(part.room)
	};
	function toldByReader(data) {
		if (!isFields(data)) return;
		switch (data.kind) {
			case TO_PAGE.state: return Object.entries(PART_SHAPES).every(([part, shape]) => !(part in data) || shape(data[part])) && isCount(data.number) ? data : void 0;
			case TO_PAGE.zoom: {
				const { factor, point, continuing } = data;
				return isMeasure(factor) && factor > 0 && isFields(point) && isMeasure(point.clientX) && isMeasure(point.clientY) && typeof continuing === "boolean" ? {
					kind: data.kind,
					factor,
					point: {
						clientX: point.clientX,
						clientY: point.clientY
					},
					continuing
				} : void 0;
			}
			case TO_PAGE.stand:
			case TO_PAGE.putBack:
			case TO_PAGE.stood:
			case TO_PAGE.unselect:
			case TO_PAGE.watchPointer:
			case TO_PAGE.moved: return { kind: data.kind };
			default: return;
		}
	}
	// src/readingzoom.ts
	var LEAST_ZOOM = .5;
	function clamped(zoom) {
		return Math.min(3, Math.max(LEAST_ZOOM, zoom));
	}
	function boundedZoom(zoom) {
		return Math.round(clamped(zoom) * 100) / 100;
	}
	function applyingZoom(read, apply) {
		let last;
		return (factor, point, continuing) => {
			const current = read();
			const exact = clamped((continuing && last?.shown === current ? last.exact : current) * factor);
			const shown = boundedZoom(exact);
			last = {
				exact,
				shown
			};
			if (shown !== current) apply(shown, point);
		};
	}
	var PINCH_RATE = .01;
	var LARGEST_TURN = 20;
	var LINE_PIXELS = 16;
	var GESTURE_GAP = 300;
	function touchPinch(event, target) {
		const [first, second] = Array.from(event.touches).filter((touch) => touch.target instanceof Node && target.contains(touch.target));
		if (first === void 0 || second === void 0) return;
		return {
			clientX: (first.clientX + second.clientX) / 2,
			clientY: (first.clientY + second.clientY) / 2,
			distance: Math.hypot(first.clientX - second.clientX, first.clientY - second.clientY)
		};
	}
	function listenForZoom(target, zoomBy, inputs, accepts = () => true) {
		const listening = new AbortController();
		const options = {
			capture: true,
			passive: false,
			signal: listening.signal
		};
		let prior;
		let wheeledAt = -Infinity;
		let distance = 0;
		let webKitScale;
		let webKitUsesTouch = false;
		const zoom = (input, factor, point) => {
			zoomBy(factor, point, prior === input);
			prior = input;
		};
		const wheeled = (input) => {
			const event = input;
			if (!event.ctrlKey || !accepts(event)) return;
			event.preventDefault();
			if (distance > 0 || webKitScale !== void 0) return;
			const pixels = event.deltaMode === WheelEvent.DOM_DELTA_LINE ? event.deltaY * LINE_PIXELS : event.deltaY;
			const turn = Math.min(LARGEST_TURN, Math.max(-20, pixels));
			if (event.timeStamp - wheeledAt > GESTURE_GAP) prior = void 0;
			wheeledAt = event.timeStamp;
			zoom("wheel", Math.exp(-turn * PINCH_RATE), event);
		};
		target.addEventListener("wheel", wheeled, options);
		if (inputs === "all" && target instanceof Node) {
			const resetTouch = () => {
				distance = 0;
				if (prior === "touch") prior = void 0;
			};
			const touched = (input) => {
				const event = input;
				const pinch = touchPinch(event, target);
				if (pinch === void 0) {
					resetTouch();
					return;
				}
				event.preventDefault();
				webKitUsesTouch = true;
				if (distance > 0 && pinch.distance > 0) zoom("touch", pinch.distance / distance, pinch);
				distance = pinch.distance;
			};
			target.addEventListener("touchstart", (event) => {
				resetTouch();
				touched(event);
			}, options);
			target.addEventListener("touchmove", touched, options);
			target.addEventListener("touchend", resetTouch, options);
			target.addEventListener("touchcancel", resetTouch, options);
		}
		if (inputs !== "wheel") {
			const gestureStarted = (event) => {
				if (accepts(event)) {
					event.preventDefault();
					webKitUsesTouch = distance > 0;
					webKitScale = 1;
					prior = void 0;
				}
			};
			const gestureChanged = (event) => {
				if (webKitScale === void 0) return;
				event.preventDefault();
				const gesture = event;
				if (!webKitUsesTouch && Number.isFinite(gesture.scale) && gesture.scale > 0) {
					zoom("gesture", gesture.scale / webKitScale, gesture);
					webKitScale = gesture.scale;
				}
			};
			const gestureEnded = (event) => {
				if (webKitScale !== void 0) {
					event.preventDefault();
					webKitScale = void 0;
				}
			};
			target.addEventListener("gesturestart", gestureStarted, options);
			target.addEventListener("gesturechange", gestureChanged, options);
			target.addEventListener("gestureend", gestureEnded, options);
		}
		return () => listening.abort();
	}
	// src/standing.ts
	var SAME = 1;
	var SLIVER = 4;
	function edgesHeldIn(element) {
		const page = element.ownerDocument;
		for (let around = element.parentElement; around !== null && around !== page.body && around !== page.documentElement; around = around.parentElement) {
			const { overflowY } = getComputedStyle(around);
			if (overflowY !== "visible" && overflowY !== "clip") {
				const top = around.getBoundingClientRect().top + around.clientTop;
				return {
					top,
					bottom: top + around.clientHeight
				};
			}
		}
		return {
			top: 0,
			bottom: page.scrollingElement?.clientHeight ?? page.defaultView?.innerHeight ?? 0
		};
	}
	function isHeld(element) {
		if (element === element.ownerDocument.documentElement) return false;
		const { position, top, bottom } = getComputedStyle(element);
		if (position === "fixed") return true;
		if (position !== "sticky" && position !== "-webkit-sticky" || top === "auto" && bottom === "auto") return false;
		const place = element.getBoundingClientRect();
		const edges = edgesHeldIn(element);
		return place.height <= edges.bottom - edges.top || Math.abs(place.top - (edges.top + parseFloat(top))) < SAME || Math.abs(place.bottom - (edges.bottom - parseFloat(bottom))) < SAME;
	}
	function standsHeld(element) {
		return isHeld(element) || element.parentElement !== null && standsHeld(element.parentElement);
	}
	function reachesBelow(element, height) {
		return element.getBoundingClientRect().bottom > height + SLIVER;
	}
	function letterBelow(element, height) {
		for (const child of element.childNodes) if (child.nodeType === Node.ELEMENT_NODE) {
			const inner = child;
			const letter = reachesBelow(inner, height) && !isHeld(inner) ? letterBelow(inner, height) : void 0;
			if (letter !== void 0) return letter;
		} else if (child.nodeType === Node.TEXT_NODE) {
			const text = child;
			const range = text.ownerDocument.createRange();
			const reaches = (from, letter) => {
				range.setStart(text, from);
				range.setEnd(text, letter + 1);
				return range.getBoundingClientRect().bottom > height + SLIVER;
			};
			let first = 0;
			let last = text.length - 1;
			if (last >= 0 && reaches(first, last)) {
				while (first < last) {
					const middle = Math.floor((first + last) / 2);
					if (reaches(first, middle)) last = middle;
					else first = middle + 1;
				}
				reaches(first, first);
				return range;
			}
		}
	}
	function standingInText(element, height, scroller) {
		const letter = reachesBelow(element, height) ? letterBelow(element, height) : void 0;
		const around = letter?.startContainer.parentElement ?? void 0;
		if (letter === void 0 || around === void 0) return;
		const { top } = letter.getBoundingClientRect();
		const moved = () => {
			const place = letter.getBoundingClientRect();
			return place.height > 0 && !standsHeld(around) ? place.top - top : void 0;
		};
		const scrolledTo = () => "scrollY" in scroller ? scroller.scrollY : scroller.scrollTop;
		let left = 0;
		let at = scrolledTo();
		return {
			putBack: () => {
				scroller.scrollBy({
					top: moved() ?? 0,
					behavior: "instant"
				});
				left = moved();
				at = scrolledTo();
			},
			holds: () => {
				const now = moved();
				return now !== void 0 && left !== void 0 && Math.abs(now - left) < SAME && Math.abs(scrolledTo() - at) < SAME;
			}
		};
	}
	// src/marking.ts
	function beginsAfter(one, other) {
		return one.block_number !== other.block_number ? one.block_number > other.block_number : one.start > other.start;
	}
	// src/pageagent/pagewords.ts
	var UNREAD_ELEMENTS = "del, s, strike, script, style, noscript, infonium-scriptless, template, infonium-translation";
	var HIDDEN_BY_STYLE = /display\s*:\s*none|visibility\s*:\s*hidden/i;
	var STYLE_ATTRIBUTE = "style";
	var OPENING_QUOTATION_MARK = "“";
	var CLOSING_QUOTATION_MARK = "”";
	var INLINE_QUOTATION = "q";
	var SPACE = /\s/u;
	var FORMAT_CHARACTER = /\p{Cf}/u;
	var COMPARISON_FORM = "NFKD";
	var PLAIN_PUNCTUATION = /* @__PURE__ */ new Map([
		["“", "\""],
		["”", "\""],
		["„", "\""],
		["«", "\""],
		["»", "\""],
		["‘", "'"],
		["’", "'"],
		["‚", "'"],
		["‐", "-"],
		["‑", "-"],
		["‒", "-"],
		["–", "-"],
		["—", "-"],
		["―", "-"]
	]);
	var REJOINING_LENGTH = 8;
	var REJOINING_REACH = 4e3;
	var UNCOMPARED = -2;
	var UNMATCHED = -1;
	var CLIPPED_SIZE = 1;
	var SHOWN_OVERFLOW = "visible";
	var forms = /* @__PURE__ */ new Map();
	function comparableForm(character) {
		const known = forms.get(character);
		if (known !== void 0) return known;
		const form = SPACE.test(character) || FORMAT_CHARACTER.test(character) ? "" : [...character.normalize(COMPARISON_FORM)].map((part) => PLAIN_PUNCTUATION.get(part) ?? part).join("").toLowerCase();
		forms.set(character, form);
		return form;
	}
	function outsidePage(box, view) {
		return box.right + view.scrollX <= 0 || box.bottom + view.scrollY <= 0;
	}
	function hasSize(element) {
		const style = element.ownerDocument.defaultView?.getComputedStyle(element);
		return style === void 0 || parseFloat(style.fontSize) !== 0;
	}
	function drawsWithin(element, holder, known) {
		const judged = known.get(element);
		if (judged !== void 0) return judged;
		const view = element.ownerDocument.defaultView;
		const style = view?.getComputedStyle(element);
		const box = element.getBoundingClientRect();
		const clipped = style !== void 0 && (style.overflowX !== SHOWN_OVERFLOW || style.overflowY !== SHOWN_OVERFLOW) && (box.width <= CLIPPED_SIZE || box.height <= CLIPPED_SIZE);
		const draws = element.checkVisibility({
			visibilityProperty: true,
			opacityProperty: true
		}) && !clipped && (view === null || !outsidePage(box, view)) && (element === holder || element.parentElement === null || drawsWithin(element.parentElement, holder, known));
		known.set(element, draws);
		return draws;
	}
	function shownText(element) {
		const shown = {
			characters: [],
			nodes: [],
			offsets: [],
			lengths: [],
			drawn: []
		};
		const known = /* @__PURE__ */ new Map();
		function add(character, node, offset, length, drawn) {
			shown.characters.push(character);
			shown.nodes.push(node);
			shown.offsets.push(offset);
			shown.lengths.push(length);
			shown.drawn.push(drawn);
		}
		function walk(parent) {
			for (const child of parent.childNodes) if (child.nodeType === Node.TEXT_NODE) {
				const drawn = drawsWithin(parent, element, known) && hasSize(parent);
				let offset = 0;
				for (const character of child.textContent ?? "") {
					add(character, child, offset, character.length, drawn);
					offset += character.length;
				}
			} else if (child.nodeType === Node.ELEMENT_NODE) {
				const inner = child;
				if (inner.matches(UNREAD_ELEMENTS) || HIDDEN_BY_STYLE.test(inner.getAttribute(STYLE_ATTRIBUTE) ?? "")) continue;
				const quotation = inner.localName === INLINE_QUOTATION;
				const drawn = quotation && drawsWithin(inner, element, known);
				if (quotation) add(OPENING_QUOTATION_MARK, inner, 0, 0, drawn);
				walk(inner);
				if (quotation) add(CLOSING_QUOTATION_MARK, inner, inner.childNodes.length, 0, drawn);
			}
		}
		walk(element);
		return shown;
	}
	function compared(characters, chosen) {
		const units = [];
		const origins = [];
		for (const index of chosen) for (const unit of comparableForm(characters[index] ?? "")) {
			units.push(unit);
			origins.push(index);
		}
		return {
			text: units.join(""),
			origins
		};
	}
	function skipTo(found, from) {
		return found === -1 || found - from > REJOINING_REACH ? Infinity : found - from;
	}
	function pairedUnits(page, block) {
		const pairs = new Array(page.length).fill(UNMATCHED);
		let inPage = 0;
		let inBlock = 0;
		while (inPage < page.length && inBlock < block.length) {
			if (page[inPage] === block[inBlock]) {
				pairs[inPage] = inBlock;
				inPage += 1;
				inBlock += 1;
				continue;
			}
			const blockAhead = block.slice(inBlock, inBlock + REJOINING_LENGTH);
			const pageAhead = page.slice(inPage, inPage + REJOINING_LENGTH);
			const inPageAgain = page.indexOf(blockAhead, inPage);
			const inBlockAgain = block.indexOf(pageAhead, inBlock);
			const pageSkip = skipTo(inPageAgain, inPage);
			const blockSkip = skipTo(inBlockAgain, inBlock);
			if (pageSkip === Infinity && blockSkip === Infinity) {
				inPage += 1;
				inBlock += 1;
			} else if (pageSkip <= blockSkip) inPage = inPageAgain;
			else inBlock = inBlockAgain;
		}
		return pairs;
	}
	function pairing(shown, chosen, block) {
		const page = compared(shown.characters, chosen);
		const pairs = pairedUnits(page.text, block.text);
		const inText = new Array(shown.characters.length).fill(UNMATCHED);
		let matched = 0;
		pairs.forEach((unit, pageUnit) => {
			const character = page.origins[pageUnit];
			const codePoint = block.origins[unit];
			if (unit === UNMATCHED || character === void 0 || codePoint === void 0) return;
			matched += 1;
			if (inText[character] === UNMATCHED) inText[character] = codePoint;
		});
		return {
			inText,
			matched
		};
	}
	function isWords(character) {
		return character.trim() !== "";
	}
	function trimmedSpan(text) {
		const characters = [...text];
		const start = characters.findIndex(isWords);
		if (start === -1) return;
		let end = characters.length;
		while (end > start && !isWords(characters[end - 1] ?? "")) end -= 1;
		return {
			start,
			end
		};
	}
	var CELL_KEY_SEPARATOR = "/";
	var cellTextsOf = /* @__PURE__ */ new WeakMap();
	function codePointLength(text) {
		return [...text].length;
	}
	function cellsOfTable(block) {
		const known = cellTextsOf.get(block);
		if (known !== void 0) return known;
		const cells = /* @__PURE__ */ new Map();
		const cellSeparator = codePointLength(block.cell_separator);
		const rowSeparator = codePointLength(block.row_separator);
		let offset = 0;
		block.text.split(block.row_separator).forEach((row, rowNumber) => {
			row.split(block.cell_separator).forEach((text, cellNumber) => {
				const length = codePointLength(text);
				cells.set(`${rowNumber}${CELL_KEY_SEPARATOR}${cellNumber}`, {
					text,
					offset,
					length
				});
				offset += length + cellSeparator;
			});
			offset += rowSeparator - cellSeparator;
		});
		cellTextsOf.set(block, cells);
		return cells;
	}
	function heldTextOf(block, place) {
		if (place.cell === void 0) return block.kind === "table" ? void 0 : {
			text: block.text,
			offset: 0,
			length: codePointLength(block.text)
		};
		return block.kind === "table" ? cellsOfTable(block).get(`${place.cell.row}${CELL_KEY_SEPARATOR}${place.cell.cell}`) : void 0;
	}
	var PageWords = class {
		element;
		text;
		shown;
		inText;
		inPage;
		constructor(element, text) {
			this.element = element;
			this.text = text;
			this.shown = shownText(element);
			const codePoints = [...text];
			const block = compared(codePoints, codePoints.map((_, index) => index));
			const every = this.shown.characters.map((_, index) => index);
			const seen = every.filter((index) => this.shown.drawn[index] === true);
			const whole = pairing(this.shown, every, block);
			const chosen = seen.length === every.length ? whole : pairing(this.shown, seen, block);
			this.inText = (chosen.matched >= whole.matched ? chosen : whole).inText;
			this.inPage = codePoints.map((character) => comparableForm(character) === "" ? UNCOMPARED : UNMATCHED);
			this.inText.forEach((codePoint, character) => {
				if (codePoint >= 0 && this.inPage[codePoint] === UNMATCHED) this.inPage[codePoint] = character;
			});
		}
		wordsOf(span) {
			let first = span.start;
			while (first < span.end && this.inPage[first] === UNCOMPARED) first += 1;
			let last = span.end - 1;
			while (last >= first && this.inPage[last] === UNCOMPARED) last -= 1;
			const begins = this.inPage[first] ?? UNMATCHED;
			const ends = this.inPage[last] ?? UNMATCHED;
			if (last < first || begins < 0 || ends < begins) return null;
			if (!this.shown.drawn.slice(begins, ends + 1).some((drawn) => drawn)) return null;
			const range = this.element.ownerDocument.createRange();
			range.setStart(this.nodeAt(begins), this.offsetAt(begins));
			range.setEnd(this.nodeAt(ends), this.offsetAt(ends) + (this.shown.lengths[ends] ?? 0));
			const view = this.element.ownerDocument.defaultView;
			return [...range.getClientRects()].some((box) => box.width > 0 && box.height > 0 && (view === null || !outsidePage(box, view))) ? range : null;
		}
		spanOf(selection) {
			const count = this.shown.characters.length;
			const first = this.firstWhere((index) => selection.comparePoint(this.nodeAt(index), this.offsetAt(index)) >= 0);
			const last = this.firstWhere((index) => selection.comparePoint(this.nodeAt(index), this.offsetAt(index) + (this.shown.lengths[index] ?? 0)) > 0) - 1;
			let start;
			let end;
			for (let index = first; index <= last && index < count; index += 1) {
				const codePoint = this.inText[index] ?? UNMATCHED;
				if (codePoint >= 0) {
					start = codePoint;
					break;
				}
			}
			for (let index = last; index >= first && index >= 0; index -= 1) {
				const codePoint = this.inText[index] ?? UNMATCHED;
				if (codePoint >= 0) {
					end = codePoint + 1;
					break;
				}
			}
			return start === void 0 || end === void 0 || end <= start ? null : {
				start,
				end
			};
		}
		nodeAt(index) {
			return this.shown.nodes[index] ?? this.element;
		}
		offsetAt(index) {
			return this.shown.offsets[index] ?? 0;
		}
		firstWhere(test) {
			let low = 0;
			let high = this.shown.characters.length;
			while (low < high) {
				const middle = low + high >> 1;
				if (test(middle)) high = middle;
				else low = middle + 1;
			}
			return low;
		}
	};
	var GLOW_WHOLE = 1150;
	var GLOW_FADE = 1250;
	var GLOW_LASTS = 2400;
	var FADE_EASING = "cubic-bezier(0.37, 0, 0.63, 1)";
	var STILL = matchMedia("(prefers-reduced-motion: reduce)");
	function drawnBy(elapsed) {
		return 1 - (1 - Math.min(Math.max(elapsed / 450, 0), 1)) ** 3;
	}
	function strengthAt(elapsed) {
		const fading = Math.min(Math.max((elapsed - GLOW_WHOLE) / GLOW_FADE, 0), 1);
		return (1 + Math.cos(Math.PI * fading)) / 2;
	}
	var LEVELS = 24;
	function levelName(prefix, level) {
		return `${prefix}-${level}`;
	}
	function levelRules(prefix, declarations, scope) {
		const within = scope === void 0 ? "" : `${scope} `;
		return Array.from({ length: LEVELS }, (_, index) => {
			const level = index + 1;
			return `${within}::highlight(${levelName(prefix, level)}) { ${declarations(level / LEVELS)} }`;
		}).join("\n");
	}
	var PERCENT$1 = 100;
	function glowColour(colour, strength) {
		return `color-mix(in srgb, ${colour} ${(strength * PERCENT$1).toFixed(1)}%, transparent)`;
	}
	var GLOW_PRIORITY = 10;
	function isText(node) {
		return node.nodeType === Node.TEXT_NODE;
	}
	function isFormula(node) {
		return node.nodeType === Node.ELEMENT_NODE && node.hasAttribute("data-latex");
	}
	function nextOutside(walker) {
		while (walker.parentNode() !== null) {
			const after = walker.nextSibling();
			if (after !== null) return after;
		}
		return null;
	}
	function piecesOf(range) {
		const root = range.commonAncestorContainer;
		if (isText(root)) return [{
			node: root,
			start: range.startOffset,
			end: range.endOffset
		}];
		const pieces = [];
		const walker = (root.ownerDocument ?? document).createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
		let node = walker.nextNode();
		while (node !== null) {
			const formula = isFormula(node);
			if (formula && range.intersectsNode(node)) pieces.push({
				node,
				start: 0,
				end: 1
			});
			if (formula || !range.intersectsNode(node)) {
				node = walker.nextSibling() ?? nextOutside(walker);
				continue;
			}
			if (isText(node)) {
				const start = node === range.startContainer ? range.startOffset : 0;
				const end = node === range.endContainer ? range.endOffset : node.length;
				if (start < end) pieces.push({
					node,
					start,
					end
				});
			}
			node = walker.nextNode();
		}
		return pieces;
	}
	function widthOf({ node, start, end }) {
		if (isFormula(node)) return node.getBoundingClientRect().width;
		const range = (node.ownerDocument ?? document).createRange();
		range.setStart(node, start);
		range.setEnd(node, end);
		return [...range.getClientRects()].reduce((sum, rectangle) => sum + rectangle.width, 0);
	}
	function strokesOf(ranges) {
		const found = ranges.map((range) => ({
			range,
			pieces: piecesOf(range)
		}));
		const widths = found.flatMap((stroke) => stroke.pieces).map(widthOf);
		const laidOut = widths.some((width) => width > 0);
		let before = 0;
		let index = 0;
		return found.map(({ range, pieces }) => ({
			range,
			pieces: pieces.map((piece) => {
				const width = laidOut ? widths[index] ?? 0 : piece.end - piece.start;
				index += 1;
				const placed = {
					...piece,
					width,
					before
				};
				before += width;
				return placed;
			})
		}));
	}
	function drawnParts(strokes, reach) {
		return strokes.flatMap(({ range, pieces }) => {
			const first = pieces[0];
			const last = pieces.at(-1);
			if (first === void 0 || last === void 0 || reach >= last.before + last.width) return [range];
			if (reach <= first.before) return [];
			const piece = pieces.find((each) => reach < each.before + each.width) ?? last;
			const part = range.cloneRange();
			const along = piece.width > 0 ? (reach - piece.before) / piece.width : 1;
			if (isFormula(piece.node)) {
				if (along < 1 / 2) part.setEndBefore(piece.node);
				else part.setEndAfter(piece.node);
			} else part.setEnd(piece.node, piece.start + Math.round(along * (piece.end - piece.start)));
			return part.collapsed ? [] : [part];
		});
	}
	var Glow = class {
		highlights;
		highlight;
		strokes = [];
		prefix = "";
		began = 0;
		atOnce = false;
		drawn = 0;
		level = 0;
		frame;
		constructor(highlights) {
			this.highlights = highlights;
		}
		begin(ranges, prefix) {
			this.end();
			if (ranges.length === 0) return;
			const highlight = new this.highlights.Highlight();
			highlight.priority = GLOW_PRIORITY;
			this.highlight = highlight;
			this.prefix = prefix;
			this.strokes = strokesOf(ranges);
			this.began = performance.now();
			this.atOnce = STILL.matches;
			this.drawn = -1;
			this.frame = requestAnimationFrame(this.step);
		}
		relight(ranges) {
			if (this.highlight === void 0) return;
			this.strokes = strokesOf(ranges);
			this.drawn = -1;
			this.draw(performance.now() - this.began);
		}
		end() {
			if (this.frame !== void 0) {
				cancelAnimationFrame(this.frame);
				this.frame = void 0;
			}
			if (this.level > 0) this.highlights.registry.delete(levelName(this.prefix, this.level));
			this.level = 0;
			this.highlight = void 0;
			this.strokes = [];
		}
		step = (now) => {
			const elapsed = now - this.began;
			if (elapsed >= 2400) {
				this.frame = void 0;
				this.end();
				return;
			}
			this.draw(elapsed);
			this.frame = requestAnimationFrame(this.step);
		};
		draw(elapsed) {
			const highlight = this.highlight;
			if (highlight === void 0) return;
			const drawn = this.atOnce ? 1 : drawnBy(elapsed);
			if (drawn !== this.drawn) {
				this.drawn = drawn;
				const last = this.strokes.at(-1)?.pieces.at(-1);
				const length = last === void 0 ? 0 : last.before + last.width;
				highlight.clear();
				for (const range of drawnParts(this.strokes, drawn * length)) highlight.add(range);
			}
			const level = Math.round(strengthAt(elapsed) * LEVELS);
			if (level !== this.level) {
				const registry = this.highlights.registry;
				if (this.level > 0) registry.delete(levelName(this.prefix, this.level));
				if (level > 0) registry.set(levelName(this.prefix, level), highlight);
				this.level = level;
			}
		}
	};
	// src/styleelements.ts
	var STYLE_ELEMENTS = {
		strong: "strong",
		emphasis: "em",
		underline: "u",
		code: "code",
		subscript: "sub",
		superscript: "sup"
	};
	// src/pageagent/pagewriter.ts
	var TRANSLATION_ELEMENT = "infonium-translation";
	var POINTED_HIGHLIGHT = "infonium-pointed";
	var LINK_ELEMENT = "a";
	var AREA_ELEMENT = "area";
	var FORMULA_ELEMENT = "code";
	var SPAN_ELEMENT = "span";
	var LINE_BREAK_ELEMENT = "br";
	var LINE_BREAK = "\n";
	var CELL_PLACE_SEPARATOR = ",";
	var LINK_ADDRESS = "href";
	var HTML_NAMESPACE = "http://www.w3.org/1999/xhtml";
	var SVG_NAMESPACE = "http://www.w3.org/2000/svg";
	var MATHML_NAMESPACE = "http://www.w3.org/1998/Math/MathML";
	var XLINK_NAMESPACE = "http://www.w3.org/1999/xlink";
	var WEB_PROTOCOLS = ["http:", "https:"];
	var NEW_TAB = "_blank";
	var NEW_TAB_FEATURES = "noopener,noreferrer";
	var MIDDLE_BUTTON = 1;
	var DRAG_DISTANCE = 4;
	var FINGER = "touch";
	var KEY_ACTIVATION = 0;
	var TOP_FRAGMENT = "top";
	var PERCENT_ESCAPE = /^%([0-9a-f]{2})$/i;
	var ESCAPE_LENGTH = 3;
	var HEXADECIMAL = 16;
	var TONES = ["light", "dark"];
	var RGB = /^rgba?\((\d+(?:\.\d+)?),\s*(\d+(?:\.\d+)?),\s*(\d+(?:\.\d+)?)/;
	var LIGHTNESS_WEIGHTS = [
		.2126,
		.7152,
		.0722
	];
	var CHANNEL_MOST = 255;
	var LIGHT_WORDS = .5;
	var CANVAS = "Canvas";
	var CLEAR = "rgba(0, 0, 0, 0)";
	var NO_IMAGE = "none";
	var DARK_SCHEME = "(prefers-color-scheme: dark)";
	function canvasRuleNow(view) {
		return `@media (prefers-color-scheme: ${view.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"}) { html { background-color: ${CANVAS}; } }`;
	}
	function toneOf(view, element) {
		const found = RGB.exec(view.getComputedStyle(element).color);
		if (found === null) return "light";
		return found.slice(1).reduce((sum, channel, index) => sum + (LIGHTNESS_WEIGHTS[index] ?? 0) * Number(channel), 0) / CHANNEL_MOST > LIGHT_WORDS ? "dark" : "light";
	}
	function pointedGlowRules(pointed, glows) {
		return TONES.map((tone) => levelRules(`${pointed}-${tone}`, (strength) => `background-color: ${glowColour(glows[tone], strength)} !important;`)).join("\n");
	}
	var RING = "#f2a900";
	var RING_EDGE = "0 0 0 5px rgb(0 0 0 / 0.45)";
	var RING_GONE = "0 0 0 5px rgb(0 0 0 / 0)";
	var PERCENT = 100;
	function ringRules(selectors, fading) {
		return `
@keyframes ${fading} {
  ${(GLOW_WHOLE / GLOW_LASTS * PERCENT).toFixed(1)}% {
    outline-color: ${RING};
    box-shadow: ${RING_EDGE};
    animation-timing-function: ${FADE_EASING};
  }
  to {
    outline-color: transparent;
    box-shadow: ${RING_GONE};
  }
}
${selectors} {
  outline-style: solid !important;
  outline-width: 3px !important;
  outline-offset: 2px !important;
  outline-color: ${RING};
  box-shadow: ${RING_EDGE};
  animation: ${fading} ${GLOW_LASTS}ms linear forwards !important;
}
`;
	}
	var pageStyle = (pointed, glows) => `
${TRANSLATION_ELEMENT} {
  display: block;
  margin: 0.35em 0 0;
  padding: 0 0 0 0.6em;
  border: 0;
  border-inline-start: 2px solid;
  opacity: 0.72;
  font-size: 0.92em;
}
${pointedGlowRules(pointed, glows)}
html, body {
  overflow-anchor: none !important;
}
a, a * {
  -webkit-user-drag: none !important;
  user-select: text !important;
}
`;
	var NAME_RADIX = 36;
	var OWN_NAME_PREFIX = "infonium-";
	function drawnName() {
		return `${OWN_NAME_PREFIX}${Math.random().toString(NAME_RADIX).slice(2, 12)}`;
	}
	function outranking(selector, name) {
		return `${selector}:not(#${name}):not(#${name})`;
	}
	function sayLanguage(element, lang) {
		if (lang === null || lang === void 0) element.removeAttribute("lang");
		else element.setAttribute("lang", lang);
	}
	var WrittenPage = class {
		document;
		view;
		ownRules;
		pointedRule;
		canvasRule;
		served = /* @__PURE__ */ new Map();
		servedLanguages = /* @__PURE__ */ new Map();
		written = /* @__PURE__ */ new Map();
		words = /* @__PURE__ */ new Map();
		name = drawnName();
		pointedHighlight = `${POINTED_HIGHLIGHT}-${this.name}`;
		glow;
		marked = false;
		rings = 0;
		constructor(document, view, glows) {
			this.document = document;
			this.view = view;
			this.ownRules = new view.CSSStyleSheet();
			this.glowIn(glows);
			this.pointedRule = new view.CSSStyleSheet();
			this.canvasRule = new view.CSSStyleSheet();
			document.adoptedStyleSheets = [
				...document.adoptedStyleSheets,
				this.canvasRule,
				this.ownRules,
				this.pointedRule
			];
			this.paintCanvas();
			this.glow = this.marksWords() ? new Glow({
				registry: view.CSS.highlights,
				Highlight: view.Highlight
			}) : void 0;
		}
		glowIn(glows) {
			this.ownRules.replaceSync(pageStyle(this.pointedHighlight, glows));
		}
		paintCanvas() {
			this.canvasRule.replaceSync("");
			const { documentElement, body } = this.document;
			if ([documentElement, body].every((element) => {
				if (element === null) return true;
				const style = this.view.getComputedStyle(element);
				return style.backgroundColor === CLEAR && style.backgroundImage === NO_IMAGE;
			})) this.canvasRule.replaceSync(canvasRuleNow(this.view));
		}
		holdsSource(element) {
			return !this.written.has(element);
		}
		shownIn(element) {
			const setting = this.written.get(element)?.setting;
			return setting === "translation" ? "translation" : setting === "both" ? "both" : "source";
		}
		wordsOf(element, text) {
			const known = this.words.get(element);
			if (known?.text === text) return known;
			const compared = new PageWords(element, text);
			this.words.set(element, compared);
			return compared;
		}
		forgetWords() {
			this.words.clear();
		}
		write(element, setting, translated, nodes, lang) {
			const before = this.written.get(element);
			const wanted = setting === "source" ? void 0 : translated;
			if (before?.held === wanted && (wanted === void 0 || before?.setting === setting)) return false;
			const served = this.served.get(element) ?? [...element.childNodes];
			this.served.set(element, served);
			if (!this.servedLanguages.has(element)) this.servedLanguages.set(element, element.getAttribute("lang"));
			const servedLanguage = this.servedLanguages.get(element) ?? null;
			this.words.delete(element);
			if (wanted === void 0) {
				element.replaceChildren(...served);
				sayLanguage(element, servedLanguage);
				this.written.delete(element);
				return true;
			}
			if (setting === "translation") {
				element.replaceChildren(...nodes());
				sayLanguage(element, lang ?? servedLanguage);
			} else {
				const beside = this.document.createElement(TRANSLATION_ELEMENT);
				sayLanguage(beside, lang);
				beside.append(...nodes());
				element.replaceChildren(...served, beside);
				sayLanguage(element, servedLanguage);
			}
			this.written.set(element, {
				setting,
				held: wanted
			});
			return true;
		}
		marksWords() {
			return "highlights" in this.view.CSS && typeof this.view.Highlight === "function";
		}
		mark(places, anew) {
			const [first] = places;
			if (first === void 0) {
				this.unmark();
				return;
			}
			this.marked = true;
			if (this.glow === void 0) {
				if (anew) {
					this.rings += 1;
					const selectors = places.map(({ selector }) => outranking(selector, this.name));
					this.pointedRule.replaceSync(ringRules(selectors.join(", "), `${this.pointedHighlight}-ring-${this.rings}`));
				}
				return;
			}
			const passages = places.map(({ passage }) => passage);
			if (anew) this.glow.begin(passages, `${this.pointedHighlight}-${toneOf(this.view, first.holder)}`);
			else this.glow.relight(passages);
		}
		unmark() {
			if (!this.marked) return;
			this.glow?.end();
			this.pointedRule.replaceSync("");
			this.marked = false;
		}
	};
	function webAddress(raw, base) {
		if (!URL.canParse(raw, base)) return null;
		const address = new URL(raw, base);
		return WEB_PROTOCOLS.includes(address.protocol) ? address : null;
	}
	function isElement(target) {
		return "nodeType" in target && target.nodeType === Node.ELEMENT_NODE;
	}
	function linkAddress(element) {
		const name = element.localName;
		const namespace = element.namespaceURI;
		if (namespace === HTML_NAMESPACE && (name === LINK_ELEMENT || name === AREA_ELEMENT)) return element.getAttribute(LINK_ADDRESS);
		if (namespace === SVG_NAMESPACE && name === LINK_ELEMENT || namespace === MATHML_NAMESPACE) return element.getAttribute(LINK_ADDRESS) ?? element.getAttributeNS(XLINK_NAMESPACE, LINK_ADDRESS);
		return null;
	}
	function linkOf(event) {
		for (const target of event.composedPath()) if (isElement(target)) {
			const address = linkAddress(target);
			if (address !== null) return address;
		}
		return null;
	}
	function withoutFragment(address) {
		return address.href.slice(0, address.href.length - address.hash.length);
	}
	function decodedFragment(fragment) {
		const bytes = [];
		const encoder = new TextEncoder();
		for (let at = 0; at < fragment.length;) {
			const escape = PERCENT_ESCAPE.exec(fragment.slice(at, at + ESCAPE_LENGTH));
			if (escape?.[1] !== void 0) {
				bytes.push(parseInt(escape[1], HEXADECIMAL));
				at += ESCAPE_LENGTH;
			} else {
				const character = String.fromCodePoint(fragment.codePointAt(at) ?? 0);
				bytes.push(...encoder.encode(character));
				at += character.length;
			}
		}
		return new TextDecoder().decode(new Uint8Array(bytes));
	}
	function scrollToFragment(page, fragment) {
		const name = decodedFragment(fragment);
		const place = page.getElementById(name) ?? page.getElementsByName(name)[0] ?? null;
		const scroller = page.scrollingElement;
		if (scroller === null) return;
		if (place === null) {
			if (name === "" || name.toLowerCase() === TOP_FRAGMENT) scroller.scrollTo({
				top: 0,
				behavior: "instant"
			});
			return;
		}
		scroller.scrollBy({
			top: place.getBoundingClientRect().top,
			behavior: "instant"
		});
	}
	function guardLinks(page, appOrigin) {
		let pressedAt;
		function follow(event) {
			const raw = linkOf(event);
			if (raw === null) return;
			event.preventDefault();
			const pressed = pressedAt;
			pressedAt = void 0;
			const byKey = event.detail === KEY_ACTIVATION;
			const stayed = pressed !== void 0 && (pressed.byFinger || Math.hypot(event.clientX - pressed.x, event.clientY - pressed.y) <= DRAG_DISTANCE);
			if (!byKey && !stayed) return;
			const address = webAddress(raw.trim(), page.baseURI);
			const app = appOrigin();
			if (address === null || app === void 0 || address.origin === app) return;
			const here = webAddress(page.baseURI, page.baseURI);
			if (here !== null && withoutFragment(address) === withoutFragment(here) && address.hash !== "") scrollToFragment(page, address.hash.slice(1));
			else window.open(address.href, NEW_TAB, NEW_TAB_FEATURES);
		}
		page.addEventListener("click", follow, true);
		page.addEventListener("auxclick", (event) => event.button === MIDDLE_BUTTON && follow(event), true);
		page.addEventListener("submit", (event) => event.preventDefault(), true);
		page.addEventListener("pointerdown", (event) => {
			pressedAt = {
				x: event.clientX,
				y: event.clientY,
				byFinger: event.pointerType === FINGER
			};
		}, {
			capture: true,
			passive: true
		});
	}
	function linesOf(page, text) {
		return text.split(LINE_BREAK).flatMap((line, index) => [...index > 0 ? [page.createElement(LINE_BREAK_ELEMENT)] : [], ...line === "" ? [] : [page.createTextNode(line)]]);
	}
	function markElement(page, mark) {
		switch (mark.kind) {
			case "link": {
				const link = page.createElement(LINK_ELEMENT);
				const address = webAddress(mark.target, page.baseURI);
				if (address !== null) link.setAttribute(LINK_ADDRESS, address.href);
				return link;
			}
			case "style": return page.createElement(Object.hasOwn(STYLE_ELEMENTS, mark.style) ? STYLE_ELEMENTS[mark.style] : SPAN_ELEMENT);
			case "formula": return page.createElement(FORMULA_ELEMENT);
		}
	}
	function writtenNodes(page, pieces) {
		return pieces.flatMap((piece) => piece.marks.reduce((content, mark) => {
			const element = markElement(page, mark);
			element.append(...content);
			return [element];
		}, linesOf(page, piece.text)));
	}
	function cellsOf(page, placing, number) {
		const selector = `[${placing.cell_attribute}^="${number}${CELL_PLACE_SEPARATOR}"]`;
		return [...page.querySelectorAll(selector)].flatMap((element) => {
			const place = cellPlaceOf(placing, element);
			return place?.number === number ? [{
				element,
				row: place.row,
				cell: place.cell
			}] : [];
		});
	}
	function cellPlaceOf(placing, element) {
		const [number, row, cell] = (element.getAttribute(placing.cell_attribute) ?? "").split(CELL_PLACE_SEPARATOR).map(Number);
		return number === void 0 || row === void 0 || cell === void 0 ? null : {
			number,
			row,
			cell
		};
	}
	function holdersOf(page, placing) {
		const selector = `[${placing.block_attribute}], [${placing.cell_attribute}]`;
		const ordered = [];
		const places = /* @__PURE__ */ new Map();
		const ofBlock = /* @__PURE__ */ new Map();
		for (const element of page.querySelectorAll(selector)) {
			const cell = element.hasAttribute(placing.cell_attribute) ? cellPlaceOf(placing, element) : null;
			const number = cell?.number ?? Number(element.getAttribute(placing.block_attribute));
			if (!Number.isInteger(number)) continue;
			places.set(element, {
				number,
				cell: cell === null ? void 0 : {
					row: cell.row,
					cell: cell.cell
				},
				order: ordered.length
			});
			ordered.push(element);
			const elements = ofBlock.get(number) ?? [];
			elements.push(element);
			ofBlock.set(number, elements);
		}
		return {
			placing,
			selector,
			ordered,
			places,
			ofBlock
		};
	}
	function blockElementOf(page, placing, number) {
		return page.querySelector(`[${placing.block_attribute}="${number}"]`);
	}
	function holderOf(page, placing, blocks, number) {
		if (!placing.placed.includes(number)) return null;
		return blocks[number]?.kind === "table" ? cellsOf(page, placing, number)[0]?.element ?? null : blockElementOf(page, placing, number);
	}
	function selectorOf(placing, holder) {
		const attribute = holder.hasAttribute(placing.cell_attribute) ? placing.cell_attribute : placing.block_attribute;
		return `[${attribute}="${holder.getAttribute(attribute) ?? ""}"]`;
	}
	function writtenOf(block) {
		return {
			block,
			held: JSON.stringify(block)
		};
	}
	function writeBlocks(writtenPage, placing, blocks, setting, translations, lang) {
		const page = writtenPage.document;
		const changed = [];
		for (const number of placing.placed) {
			const block = blocks[number];
			const translated = translations.get(number);
			if (block === void 0) continue;
			if (block.kind !== "table") {
				const element = blockElementOf(page, placing, number);
				const pieces = translated?.block.kind === "text" ? translated.block.pieces : void 0;
				if (element !== null && writtenPage.write(element, setting, pieces === void 0 ? void 0 : translated?.held, () => pieces === void 0 ? [] : writtenNodes(page, pieces), lang)) changed.push(element);
				continue;
			}
			const rows = translated?.block.kind === "table" ? translated.block.cells : [];
			for (const { element, row, cell } of cellsOf(page, placing, number)) {
				const written = rows[row]?.[cell];
				const unchanged = written === void 0 || setting === "both" && written.likeSource;
				if (writtenPage.write(element, setting, unchanged ? void 0 : written.text, () => linesOf(page, written?.text ?? ""), lang)) changed.push(element);
			}
		}
		return changed;
	}
	// src/pageagent/pagehighlights.ts
	var HIGHLIGHT_PREFIX = "infonium-marked";
	var LOOKS = ["words", "whole"].flatMap((extent) => [false, true].flatMap((opened) => [false, true].map((commented) => ({
		extent,
		opened,
		commented
	}))));
	var WORDS_INK = "#1f2328";
	var WORDS_BACKGROUND = "#cdeccb";
	var OPENED_WORDS_BACKGROUND = "#86cf80";
	var WORDS_UNDERLINE = "#2f7d32";
	var WHOLE_BACKGROUND = "rgb(134 207 128 / 0.35)";
	var OPENED_WHOLE_BACKGROUND = "rgb(134 207 128 / 0.5)";
	var WHOLE_UNDERLINE = "#5fa85b";
	var UNDERLINE_THICKNESS = "2px";
	var IMPORTANT = " !important";
	function nameOf({ extent, opened, commented }, suffix) {
		return `${HIGHLIGHT_PREFIX}-${extent}-${opened ? "opened" : "kept"}-${commented ? "commented" : "bare"}-${suffix}`;
	}
	function priorityOf({ extent, opened, commented }) {
		return (extent === "words" ? 4 : 0) + (opened ? 2 : 0) + (commented ? 1 : 0);
	}
	function declarationsOf({ extent, opened, commented }) {
		const words = extent === "words";
		const background = words ? opened ? OPENED_WORDS_BACKGROUND : WORDS_BACKGROUND : opened ? OPENED_WHOLE_BACKGROUND : WHOLE_BACKGROUND;
		const underline = words ? `solid ${WORDS_UNDERLINE}` : `dotted ${WHOLE_UNDERLINE}`;
		return [
			`background-color: ${background}${IMPORTANT};`,
			...words ? [`color: ${WORDS_INK}${IMPORTANT};`] : [],
			...commented ? [`text-decoration: underline ${underline} ${UNDERLINE_THICKNESS}${IMPORTANT};`] : []
		].join(" ");
	}
	function contentsOf(element) {
		const range = element.ownerDocument.createRange();
		range.selectNodeContents(element);
		return range;
	}
	function contains(rectangle, x, y) {
		return rectangle.left <= x && x <= rectangle.right && rectangle.top <= y && y <= rectangle.bottom;
	}
	function listening() {}
	var PageHighlights = class {
		writtenPage;
		suffix;
		wholeRules;
		drawn = [];
		constructor(writtenPage) {
			this.writtenPage = writtenPage;
			this.suffix = writtenPage.name;
			const view = writtenPage.view;
			const style = new view.CSSStyleSheet();
			style.replaceSync(LOOKS.map((look) => `::highlight(${nameOf(look, this.suffix)}) { ${declarationsOf(look)} }`).join("\n"));
			this.wholeRules = new view.CSSStyleSheet();
			const page = writtenPage.document;
			page.adoptedStyleSheets = [
				style,
				this.wholeRules,
				...page.adoptedStyleSheets
			];
		}
		draw(holders, blocks, marked, opened) {
			const writtenPage = this.writtenPage;
			const registry = writtenPage.marksWords();
			const ranges = /* @__PURE__ */ new Map();
			const tinted = /* @__PURE__ */ new Map();
			const drawn = [];
			for (const highlight of marked) for (const anchor of highlight.anchors) {
				const block = blocks[anchor.block_number];
				for (const element of holders.ofBlock.get(anchor.block_number) ?? []) {
					const place = holders.places.get(element);
					const held = block === void 0 || place === void 0 ? void 0 : heldTextOf(block, place);
					if (held === void 0 || !element.isConnected) continue;
					const span = {
						start: Math.max(anchor.start - held.offset, 0),
						end: Math.min(anchor.end - held.offset, held.length)
					};
					if (span.end <= span.start) continue;
					const words = registry && writtenPage.shownIn(element) !== "translation" ? writtenPage.wordsOf(element, held.text).wordsOf(span) : null;
					const look = {
						extent: words === null ? "whole" : "words",
						opened: highlight.id === opened,
						commented: highlight.commented
					};
					const range = words ?? contentsOf(element);
					const name = nameOf(look, this.suffix);
					if (registry) ranges.set(name, [...ranges.get(name) ?? [], range]);
					else {
						const known = tinted.get(name) ?? {
							look,
							selectors: []
						};
						known.selectors.push(outranking(selectorOf(holders.placing, element), writtenPage.name));
						tinted.set(name, known);
					}
					drawn.push({
						id: highlight.id,
						holder: element,
						range,
						begins: highlight.anchors[0]
					});
				}
			}
			if (registry) {
				const view = writtenPage.view;
				for (const look of LOOKS) {
					const name = nameOf(look, this.suffix);
					const highlight = new view.Highlight(...ranges.get(name) ?? []);
					highlight.priority = priorityOf(look);
					view.CSS.highlights.set(name, highlight);
				}
			}
			this.wholeRules.replaceSync([...tinted.values()].map(({ look, selectors }) => `${selectors.join(", ")} { ${declarationsOf(look)} }`).join("\n"));
			const holding = new Set(drawn.map(({ holder }) => holder));
			for (const { holder } of this.drawn) if (!holding.has(holder)) holder.removeEventListener("click", listening);
			for (const holder of holding) holder.addEventListener("click", listening);
			this.drawn = drawn;
		}
		pressed(holders, event) {
			if (linkOf(event) !== null || this.writtenPage.document.getSelection()?.isCollapsed === false) return;
			const target = event.target;
			const holder = target instanceof this.writtenPage.view.Element ? target.closest(holders.selector) : null;
			let found;
			for (const drawn of this.drawn) if (drawn.holder === holder && (found === void 0 || !beginsAfter(found.begins, drawn.begins)) && [...drawn.range.getClientRects()].some((rectangle) => contains(rectangle, event.clientX, event.clientY))) found = drawn;
			return found?.id;
		}
	};
	// src/pageagent/pageselection.ts
	var SETTLING = 400;
	var LINE_HEIGHTS = 2;
	function nodeAfter(container, offset) {
		if (container.nodeType === Node.TEXT_NODE) return offset < (container.textContent ?? "").length ? container : following(container);
		return container.childNodes[offset] ?? following(container);
	}
	function nodeBefore(container, offset) {
		if (container.nodeType === Node.TEXT_NODE) return offset > 0 ? container : preceding(container);
		const before = container.childNodes[offset - 1];
		return before === void 0 ? preceding(container) : deepestLast(before);
	}
	function deepestLast(node) {
		let last = node;
		while (last.lastChild !== null) last = last.lastChild;
		return last;
	}
	function following(node) {
		for (let at = node; at !== null; at = at.parentNode) if (at.nextSibling !== null) return at.nextSibling;
		return null;
	}
	function preceding(node) {
		const sibling = node.previousSibling;
		return sibling === null ? node.parentNode : deepestLast(sibling);
	}
	function elementOf(node) {
		return node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement;
	}
	function holdersIn(holders, selection) {
		const start = nodeAfter(selection.startContainer, selection.startOffset);
		let first = start === null ? null : elementOf(start)?.closest(holders.selector) ?? null;
		for (let node = start; first === null && node !== null; node = node.firstChild ?? following(node)) first = holders.places.has(node) ? node : null;
		let last = null;
		for (let node = nodeBefore(selection.endContainer, selection.endOffset); last === null && node !== null; node = preceding(node)) last = elementOf(node)?.closest(holders.selector) ?? null;
		const from = first === null ? void 0 : holders.places.get(first)?.order;
		const to = last === null ? void 0 : holders.places.get(last)?.order;
		return from === void 0 || to === void 0 ? [] : holders.ordered.slice(from, to + 1);
	}
	function partIn(selection, element) {
		const part = element.ownerDocument.createRange();
		part.selectNodeContents(element);
		if (element.contains(selection.startContainer)) part.setStart(selection.startContainer, selection.startOffset);
		if (element.contains(selection.endContainer)) part.setEnd(selection.endContainer, selection.endOffset);
		return part;
	}
	function holdsWords(range) {
		return range.toString().trim() !== "";
	}
	function selectedIn(writtenPage, element, text, selection) {
		if (!element.contains(selection.startContainer) && !element.contains(selection.endContainer)) return (element.textContent ?? "").trim() === "" ? void 0 : trimmedSpan(text);
		const part = partIn(selection, element);
		if (!holdsWords(part)) return;
		const shown = writtenPage.shownIn(element);
		if (shown === "translation") return trimmedSpan(text);
		const span = writtenPage.wordsOf(element, text).spanOf(part);
		if (span !== null) return span;
		const translation = shown === "both" ? element.querySelector(TRANSLATION_ELEMENT) : null;
		return translation !== null && holdsWords(partIn(part, translation)) ? trimmedSpan(text) : void 0;
	}
	function selectedPassage(writtenPage, holders, blocks, selection) {
		const spans = /* @__PURE__ */ new Map();
		for (const element of holdersIn(holders, selection)) {
			const place = holders.places.get(element);
			const block = place === void 0 ? void 0 : blocks[place.number];
			const held = block === void 0 || place === void 0 ? void 0 : heldTextOf(block, place);
			const span = held === void 0 ? void 0 : selectedIn(writtenPage, element, held.text, selection);
			if (place === void 0 || held === void 0 || span === void 0) continue;
			const known = spans.get(place.number);
			const start = span.start + held.offset;
			const end = span.end + held.offset;
			spans.set(place.number, {
				start: Math.min(start, known?.start ?? start),
				end: Math.max(end, known?.end ?? end)
			});
		}
		const passage = [...spans.entries()].sort(([first], [second]) => first - second).map(([block, { start, end }]) => ({
			block,
			start,
			end
		}));
		return passage.length === 0 ? void 0 : passage;
	}
	function lastCharacter(selection) {
		const page = selection.startContainer.ownerDocument;
		const start = selection.startContainer;
		if (page === null) return;
		for (let node = nodeBefore(selection.endContainer, selection.endOffset); node !== null; node = node.contains(start) ? null : preceding(node)) {
			if (node.nodeType !== Node.TEXT_NODE) continue;
			const text = node.textContent ?? "";
			const from = node === start ? selection.startOffset : 0;
			let end = node === selection.endContainer ? selection.endOffset : text.length;
			while (end > from && (text[end - 1] ?? " ").trim() === "") end -= 1;
			if (end > from) {
				const character = page.createRange();
				character.setStart(node, Math.max(from, end - 1));
				character.setEnd(node, end);
				if (character.getBoundingClientRect().height > 0) {
					const line = page.createRange();
					line.setStart(node, from);
					line.setEnd(node, end);
					return {
						character,
						line
					};
				}
			}
		}
	}
	function endOf(selection) {
		const found = lastCharacter(selection);
		const last = found?.character.getBoundingClientRect();
		if (found === void 0 || last === void 0) return;
		const left = [...found.line.getClientRects()].filter((box) => box.height > 0 && box.height <= last.height * LINE_HEIGHTS && box.top < last.bottom && box.bottom > last.top && box.left <= last.left).reduce((leftmost, box) => Math.min(leftmost, box.left), last.left);
		return {
			x: left,
			y: last.top,
			width: last.right - left,
			height: last.height
		};
	}
	function samePlace(one, other) {
		return one.x === other.x && one.y === other.y && one.width === other.width && one.height === other.height;
	}
	var PageSelection = class {
		page;
		selectable;
		handing;
		pressing = false;
		handed;
		settling = 0;
		moving = 0;
		constructor(page, view, selectable, handing) {
			this.page = page;
			this.selectable = selectable;
			this.handing = handing;
			const passive = { passive: true };
			const scrolling = {
				capture: true,
				passive: true
			};
			page.addEventListener("pointerdown", () => this.pressing = true, passive);
			page.addEventListener("pointerup", this.released, passive);
			page.addEventListener("pointercancel", this.released, passive);
			page.addEventListener("selectionchange", this.changed);
			page.addEventListener("click", this.clicked);
			view.addEventListener("scroll", this.moved, scrolling);
			view.addEventListener("resize", this.moved, passive);
		}
		selectedHolders() {
			const range = this.rangeOf();
			const holders = this.selectable()?.holders;
			return range === void 0 || holders === void 0 ? [] : holdersIn(holders, range);
		}
		clear() {
			this.page.getSelection()?.removeAllRanges();
			this.letGo();
		}
		letGo() {
			clearTimeout(this.settling);
			if (this.handed !== void 0) {
				this.handed = void 0;
				this.handing.unselected();
			}
		}
		rangeOf() {
			const selection = this.page.getSelection();
			return selection !== null && selection.rangeCount > 0 && !selection.isCollapsed ? selection.getRangeAt(0) : void 0;
		}
		handOver() {
			clearTimeout(this.settling);
			const range = this.rangeOf();
			const selectable = this.selectable();
			const spans = range === void 0 || selectable === void 0 ? void 0 : selectedPassage(selectable.writtenPage, selectable.holders, selectable.blocks, range);
			const end = range === void 0 || spans === void 0 ? void 0 : endOf(range);
			if (spans === void 0 || end === void 0) {
				this.letGo();
				return;
			}
			this.handed = {
				spans,
				end
			};
			this.handing.selected(spans, end);
		}
		released = () => {
			this.pressing = false;
			setTimeout(() => this.handOver());
		};
		changed = () => {
			clearTimeout(this.settling);
			if (this.page.getSelection()?.isCollapsed !== false) this.letGo();
			else if (!this.pressing) this.settling = window.setTimeout(() => this.handOver(), SETTLING);
		};
		moved = () => {
			if (this.handed === void 0 || this.moving !== 0) return;
			this.moving = requestAnimationFrame(() => {
				this.moving = 0;
				const range = this.rangeOf();
				const end = range === void 0 ? void 0 : endOf(range);
				const handed = this.handed;
				if (handed === void 0) return;
				if (end === void 0) this.letGo();
				else if (!samePlace(end, handed.end)) {
					this.handed = {
						spans: handed.spans,
						end
					};
					this.handing.selected(handed.spans, end);
				}
			});
		};
		clicked = (event) => {
			const selectable = this.selectable();
			const highlight = selectable?.highlights.pressed(selectable.holders, event);
			if (highlight !== void 0) this.handing.pressed(highlight);
		};
	};
	// src/scrolling.ts
	function scrolls(overflow) {
		return overflow === "auto" || overflow === "scroll";
	}
	// src/pageagent/pageroom.ts
	function placeOf(element) {
		const place = element.getBoundingClientRect();
		return {
			element,
			top: place.top,
			height: place.height
		};
	}
	function placeToKeep(page, holders, pointed, at = 0) {
		const shown = page.documentElement.clientHeight;
		const place = pointed === null ? void 0 : placeOf(pointed);
		if (place !== void 0 && place.top + place.height > 0 && place.top < shown && place.height > 0) return place;
		for (const element of page.querySelectorAll(holders)) {
			const held = placeOf(element);
			if (held.height > 0 && held.top + held.height > at) return held;
		}
	}
	function keepingPlace(before, view, change, at = 0) {
		change();
		if (before === void 0 || !before.element.isConnected) return;
		const share = before.height > 0 ? Math.min(1, Math.max(0, (at - before.top) / before.height)) : 0;
		const after = placeOf(before.element);
		const shift = after.top + share * after.height - (before.top + share * before.height);
		if (Math.abs(shift) >= 1) view.scrollBy({
			top: shift,
			behavior: "instant"
		});
	}
	function bringIntoView(view, passage, room) {
		const page = view.document;
		for (let ancestor = passage.startContainer.parentElement; ancestor !== null; ancestor = ancestor.parentElement) {
			const isPage = ancestor === page.scrollingElement;
			const style = view.getComputedStyle(ancestor);
			const place = passage.getBoundingClientRect();
			const shown = isPage ? new DOMRect(0, room.top, page.documentElement.clientWidth, room.bottom - room.top) : ancestor.getBoundingClientRect();
			if ((isPage || scrolls(style.overflowY)) && ancestor.scrollHeight > ancestor.clientHeight) {
				const margin = Math.max(0, (shown.height - place.height) / 2);
				ancestor.scrollBy({
					top: place.top - shown.top - margin,
					behavior: "instant"
				});
			}
			if ((isPage || scrolls(style.overflowX)) && ancestor.scrollWidth > ancestor.clientWidth) {
				const margin = Math.max(0, (shown.width - place.width) / 2);
				ancestor.scrollBy({
					left: place.left - shown.left - margin,
					behavior: "instant"
				});
			}
		}
	}
	var MOVED = 1;
	var PassageFollowing = class {
		view;
		room;
		ended;
		followed;
		left;
		pending = 0;
		constructor(view, room, ended) {
			this.view = view;
			this.room = room;
			this.ended = ended;
			const page = view.document;
			const resized = new view.ResizeObserver(this.bringAgain);
			resized.observe(page.documentElement);
			if (page.body !== null) resized.observe(page.body);
			view.addEventListener("resize", this.bringAgain);
			page.addEventListener("load", this.bringAgain, true);
			page.fonts.addEventListener("loadingdone", this.bringAgain);
			view.addEventListener("scroll", this.scrolled, { passive: true });
		}
		follow(passage) {
			this.followed = passage;
			this.left = this.scrollTop();
		}
		renew(passage) {
			if (this.followed !== void 0) this.follow(passage);
		}
		leave() {
			const followed = this.followed !== void 0;
			this.followed = void 0;
			return followed;
		}
		bringAgain = () => {
			if (this.followed === void 0 || this.pending !== 0) return;
			this.pending = requestAnimationFrame(() => {
				this.pending = 0;
				if (this.followed !== void 0) {
					bringIntoView(this.view, this.followed, this.room());
					this.left = this.scrollTop();
				}
			});
		};
		scrollTop() {
			return this.view.document.scrollingElement?.scrollTop;
		}
		scrolled = () => {
			const top = this.scrollTop();
			if (this.followed !== void 0 && top !== void 0 && this.left !== void 0 && Math.abs(top - this.left) > MOVED) {
				this.followed = void 0;
				this.ended();
			}
		};
	};
	// src/pageagent/agent.ts
	var PAGE_ATTRIBUTE = "data-infonium-page";
	var PARSING = "loading";
	var LOADED = "complete";
	var STREAMED = /* @__PURE__ */ new Set(["wheel", "touchmove"]);
	var STREAM_TOLD_EVERY = 100;
	var view = window;
	var page = document;
	var port;
	var parsed = page.readyState !== PARSING;
	var state = {};
	var unsettled = /* @__PURE__ */ new Set();
	var unsettledNumber;
	var written = /* @__PURE__ */ new Map();
	var shown;
	var holders;
	var wasOnShow = false;
	var shownAct;
	var kept;
	var keeping;
	var zoomFromInput;
	function tell(message) {
		port?.postMessage(message);
	}
	function isWhole(given) {
		return STATE_PARTS.every((part) => part in given);
	}
	function roomNow() {
		return state.view?.room ?? {
			top: 0,
			bottom: view.innerHeight
		};
	}
	function selectable() {
		return shown !== void 0 && holders !== void 0 && state.document !== void 0 && state.view?.onShow === true && state.highlights?.handed === true ? {
			writtenPage: shown.writtenPage,
			highlights: shown.highlights,
			holders,
			blocks: state.document.blocks
		} : void 0;
	}
	function pointedPlaceOf(writtenPage, asked, span) {
		const { blocks } = asked.document;
		const block = blocks[span.block];
		const holder = holderOf(page, asked.document, blocks, span.block);
		if (block === void 0 || holder === null) return;
		const words = block.kind !== "table" && writtenPage.holdsSource(holder) ? writtenPage.wordsOf(holder, block.text).wordsOf({
			start: span.start,
			end: span.end
		}) : null;
		const whole = page.createRange();
		whole.selectNodeContents(holder);
		return {
			holder,
			selector: selectorOf(asked.document, holder),
			passage: words ?? whole
		};
	}
	function write(now, asked) {
		const { writtenPage, selection } = now;
		const { document: placed, writing, pointed } = asked;
		const first = pointed?.spans[0];
		const holder = first === void 0 ? null : holderOf(page, placed, placed.blocks, first.block);
		const selected = new Set(selection.selectedHolders());
		keepingPlace(placeToKeep(page, holders?.selector ?? "", holder), view, () => {
			if (writeBlocks(writtenPage, placed, placed.blocks, writing.setting, written, writing.lang ?? void 0).some((element) => selected.has(element))) selection.clear();
		});
	}
	function point(now, asked) {
		const { writtenPage, following } = now;
		const pointed = asked.pointed;
		if (pointed === null) {
			writtenPage.unmark();
			following.follow(void 0);
			shownAct = void 0;
			return;
		}
		const first = shownAct !== pointed.act;
		const places = pointed.spans.flatMap((span) => {
			const place = pointedPlaceOf(writtenPage, asked, span);
			return place === void 0 ? [] : [place];
		});
		const start = places[0];
		if (start === void 0) {
			writtenPage.unmark();
			following.follow(void 0);
			if (first) tell({
				kind: TO_READER.lost,
				act: pointed.act
			});
		} else {
			writtenPage.mark(places, first);
			if (first) {
				bringIntoView(view, start.passage, asked.view.room);
				following.follow(start.passage);
			} else following.renew(start.passage);
		}
		shownAct = pointed.act;
	}
	function draw(now, asked) {
		if (holders !== void 0) {
			const { marked, opened } = asked.highlights;
			now.highlights.draw(holders, asked.document.blocks, marked, opened ?? void 0);
		}
	}
	function relaidOut(now) {
		let relaying = 0;
		const relaid = () => {
			if (relaying === 0) relaying = requestAnimationFrame(() => {
				relaying = 0;
				now.writtenPage.forgetWords();
				if (isWhole(state) && state.view.onShow) {
					point(now, state);
					draw(now, state);
				}
			});
		};
		if (page.readyState !== LOADED) view.addEventListener("load", relaid, { once: true });
		page.addEventListener("toggle", relaid, true);
		view.addEventListener("resize", relaid);
		return relaid;
	}
	function zoomPage(now, relaid) {
		const body = page.body;
		if (body === null) return;
		page.documentElement.style.setProperty("touch-action", "pan-x pan-y", "important");
		const originalZoom = body.style.getPropertyValue("zoom");
		const originalPriority = body.style.getPropertyPriority("zoom");
		let natural = 1;
		let zoom = 1;
		zoomFromInput = applyingZoom(() => zoom, (next, point) => {
			if (state.view?.onShow !== true) return;
			stopKeeping();
			if (now.following.leave()) tell({ kind: TO_READER.unfollowed });
			if (zoom === 1) natural = parseFloat(view.getComputedStyle(body).zoom) || 1;
			const at = Math.max(0, Math.min(point.clientY, view.innerHeight));
			keepingPlace(placeToKeep(page, holders?.selector ?? "", null, at), view, () => {
				if (next === 1) body.style.setProperty("zoom", originalZoom, originalPriority);
				else body.style.setProperty("zoom", String(natural * next), "important");
			}, at);
			zoom = next;
			relaid();
		});
		listenForZoom(page, zoomFromInput, "all");
	}
	function canvasKept(now) {
		const paint = () => now.writtenPage.paintCanvas();
		const sheetCame = ({ target }) => {
			if (target instanceof view.HTMLLinkElement || target instanceof view.HTMLStyleElement) paint();
		};
		if (page.readyState !== LOADED) {
			page.addEventListener("load", sheetCame, true);
			page.addEventListener("error", sheetCame, true);
			view.addEventListener("load", paint, { once: true });
		}
		view.addEventListener("resize", paint);
		view.matchMedia(DARK_SCHEME).addEventListener("change", paint);
	}
	function begin(asked) {
		const writtenPage = new WrittenPage(page, view, asked.app.glows);
		const now = {
			writtenPage,
			highlights: new PageHighlights(writtenPage),
			selection: new PageSelection(page, view, selectable, {
				selected: (spans, end) => tell({
					kind: TO_READER.selected,
					spans,
					end
				}),
				unselected: () => tell({ kind: TO_READER.unselected }),
				pressed: (highlight) => tell({
					kind: TO_READER.pressed,
					highlight
				})
			}),
			following: new PassageFollowing(view, roomNow, () => tell({ kind: TO_READER.unfollowed }))
		};
		zoomPage(now, relaidOut(now));
		canvasKept(now);
		return now;
	}
	function showAsked(asked, changed) {
		const now = shown ?? begin(asked);
		shown = now;
		if (changed.has("app")) now.writtenPage.glowIn(asked.app.glows);
		if (changed.has("document")) {
			holders = holdersOf(page, asked.document);
			now.writtenPage.forgetWords();
		}
		const { onShow } = asked.view;
		const cameOnShow = onShow && !wasOnShow;
		wasOnShow = onShow;
		if (!onShow) {
			now.writtenPage.unmark();
			now.following.follow(void 0);
			now.selection.letGo();
			shownAct = void 0;
			return;
		}
		if (!asked.highlights.handed) now.selection.letGo();
		const shows = (...parts) => cameOnShow || parts.some((part) => changed.has(part));
		if (shows("document", "writing", "pointed")) write(now, asked);
		if (shows("document", "writing", "pointed")) point(now, asked);
		else if (changed.has("view")) now.following.bringAgain();
		if (shows("document", "writing", "highlights")) draw(now, asked);
	}
	function settle() {
		const number = unsettledNumber;
		if (!parsed || number === void 0 || !isWhole(state)) return;
		const changed = unsettled;
		unsettled = /* @__PURE__ */ new Set();
		unsettledNumber = void 0;
		try {
			showAsked(state, changed);
		} finally {
			tell({
				kind: TO_READER.shown,
				state: number
			});
		}
	}
	function take(change) {
		for (const part of STATE_PARTS) if (part in change) {
			Object.assign(state, { [part]: change[part] });
			unsettled.add(part);
		}
		if (change.writing !== void 0) written = new Map(change.writing.translation.map(([number, block]) => [number, writtenOf(block)]));
		unsettledNumber = change.number;
		settle();
	}
	function standingNow() {
		let around = holders?.ordered.find((holder) => holder.getBoundingClientRect().bottom > 0 && !standsHeld(holder)) ?? null;
		for (; around !== null; around = around.parentElement) {
			const standing = around.getBoundingClientRect().top <= 0 || around.parentElement === null ? standingInText(around, 0, view) : void 0;
			if (standing !== void 0) return standing;
		}
	}
	function stopKeeping() {
		keeping?.abort();
		keeping = void 0;
	}
	function stand() {
		stopKeeping();
		const standing = shown === void 0 || state.view?.onShow !== true ? void 0 : kept?.holds() ? kept : standingNow();
		kept = standing;
		if (standing === void 0) return false;
		const own = new AbortController();
		keeping = own;
		view.addEventListener("resize", () => {
			standing.putBack();
			requestAnimationFrame(() => own.signal.aborted || standing.putBack());
		}, { signal: own.signal });
		return true;
	}
	function heard(data) {
		const told = toldByReader(data);
		switch (told?.kind) {
			case TO_PAGE.state:
				take(told);
				break;
			case TO_PAGE.zoom:
				zoomFromInput?.(told.factor, told.point, told.continuing);
				break;
			case TO_PAGE.stand:
				tell({
					kind: TO_READER.standing,
					held: stand()
				});
				break;
			case TO_PAGE.putBack:
				if (keeping !== void 0) kept?.putBack();
				break;
			case TO_PAGE.stood:
				stopKeeping();
				break;
			case TO_PAGE.unselect:
				shown?.selection.clear();
				break;
			case TO_PAGE.watchPointer:
				page.addEventListener("pointermove", entered);
				page.addEventListener("pointerup", entered);
				break;
			case TO_PAGE.moved:
				shown?.following.leave();
				break;
			case void 0:
		}
	}
	guardLinks(page, () => state.app?.origin);
	function entered(event) {
		if (event.pointerType === "mouse" && !event.buttons) {
			page.removeEventListener("pointermove", entered);
			page.removeEventListener("pointerup", entered);
			tell({ kind: TO_READER.entered });
		}
	}
	page.addEventListener("keydown", (event) => {
		if (dismissesPreview(event)) tell({ kind: TO_READER.dismissPreview });
	});
	var toldAt = /* @__PURE__ */ new Map();
	for (const kind of READER_INPUT) page.addEventListener(kind, (event) => {
		stopKeeping();
		if (shown?.following.leave() === true) tell({ kind: TO_READER.unfollowed });
		const last = toldAt.get(kind);
		if (STREAMED.has(kind) && last !== void 0 && event.timeStamp - last < STREAM_TOLD_EVERY) return;
		toldAt.set(kind, event.timeStamp);
		tell({
			kind: TO_READER.input,
			input: kind
		});
	}, {
		capture: true,
		passive: true
	});
	view.addEventListener("pagehide", ({ persisted }) => {
		if (!persisted) tell({ kind: TO_READER.left });
	});
	if (!parsed) page.addEventListener("DOMContentLoaded", () => {
		parsed = true;
		settle();
	}, { once: true });
	view.addEventListener("message", (event) => {
		const [given] = event.ports;
		const answered = event.source === parent && isAnswer(event.data) && given !== void 0;
		if (port !== void 0 || !answered) return;
		port = given;
		port.onmessage = ({ data }) => heard(data);
	});
	var hello = {
		kind: HELLO,
		item: page.documentElement.getAttribute(PAGE_ATTRIBUTE)
	};
	parent.postMessage(hello, "*");
})();
