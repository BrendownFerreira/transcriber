// Renders only the rows near the viewport. Rows can have any height: they are measured
// when shown and estimated before that.
const OVERSCAN = 600;

export class VirtualList {
  #items = [];
  #heights = new Map(); // item id -> measured height
  #offsets = [0];
  #rows = new Map(); // item id -> element
  #observer;

  constructor(scroller, { create, bind, estimate }) {
    this.scroller = scroller;
    this.create = create;
    this.bind = bind;
    this.estimate = estimate;
    this.body = document.createElement("div");
    this.body.className = "rows";
    this.body.setAttribute("role", "list");
    scroller.append(this.body);
    scroller.addEventListener("scroll", () => this.render(), { passive: true });
    this.#observer = new ResizeObserver(() => this.render());
    this.#observer.observe(scroller);
  }

  get renderedCount() { return this.#rows.size; }
  row(id) { return this.#rows.get(id); }

  set(items) {
    this.#items = items;
    this.#measureOffsets();
    this.render();
  }

  scrollTo(index, align = "nearest") {
    if (index < 0 || index >= this.#items.length) return;
    // Twice: the first pass measures rows that were only estimated.
    for (let pass = 0; pass < 2; pass++) {
      const top = this.#offsets[index];
      const bottom = this.#offsets[index + 1];
      const { scrollTop, clientHeight } = this.scroller;
      if (align === "center") this.scroller.scrollTop = (top + bottom - clientHeight) / 2;
      else if (top < scrollTop) this.scroller.scrollTop = top;
      else if (bottom > scrollTop + clientHeight) this.scroller.scrollTop = bottom - clientHeight;
      this.render();
    }
  }

  render() {
    const { scrollTop, clientHeight } = this.scroller;
    if (!clientHeight) return;
    const first = this.#indexAt(scrollTop - OVERSCAN);
    const last = this.#indexAt(scrollTop + clientHeight + OVERSCAN);

    const wanted = new Map();
    for (let i = first; i <= last && i < this.#items.length; i++) wanted.set(this.#items[i].id, i);
    const focused = [...this.#rows].find(([, row]) => row.contains(document.activeElement))?.[0];
    if (focused !== undefined && !wanted.has(focused)) {
      const i = this.#items.findIndex((item) => item.id === focused);
      if (i >= 0) wanted.set(focused, i); // never pull the row out from under someone typing
    }
    for (const [id, row] of this.#rows) {
      if (wanted.has(id)) continue;
      this.#observer.unobserve(row);
      row.remove();
      this.#rows.delete(id);
    }

    const order = [...wanted].sort((a, b) => a[1] - b[1]);
    let after = null;
    for (const [id, index] of order) {
      let row = this.#rows.get(id);
      const isNew = !row;
      if (isNew) {
        row = this.create(this.#items[index]);
        this.#rows.set(id, row);
      }
      // Moving a focused element would blur it, so only touch rows that are out of place.
      const expected = after ? after.nextElementSibling : this.body.firstElementChild;
      if (expected !== row && (isNew || !row.contains(document.activeElement))) {
        after ? after.after(row) : this.body.prepend(row);
      }
      this.bind(row, this.#items[index], index);
      if (isNew) this.#observer.observe(row);
      after = row;
    }

    let shift = 0;
    let changed = false;
    for (const [id, index] of order) {
      const height = this.#rows.get(id).offsetHeight;
      const known = this.#offsets[index + 1] - this.#offsets[index];
      if (height === known) continue;
      this.#heights.set(id, height);
      changed = true;
      if (this.#offsets[index + 1] <= scrollTop) shift += height - known;
    }
    if (changed) this.#measureOffsets();
    this.body.style.height = `${this.#offsets.at(-1)}px`;
    if (shift) this.scroller.scrollTop = scrollTop + shift;
    for (const [id, index] of order) this.#rows.get(id).style.transform = `translateY(${this.#offsets[index]}px)`;
  }

  #measureOffsets() {
    const offsets = new Array(this.#items.length + 1);
    offsets[0] = 0;
    this.#items.forEach((item, i) => {
      offsets[i + 1] = offsets[i] + (this.#heights.get(item.id) ?? this.estimate(item));
    });
    this.#offsets = offsets;
  }

  #indexAt(y) {
    let low = 0;
    let high = this.#items.length;
    while (low < high) {
      const middle = (low + high) >> 1;
      if (this.#offsets[middle + 1] <= y) low = middle + 1;
      else high = middle;
    }
    return low;
  }
}
