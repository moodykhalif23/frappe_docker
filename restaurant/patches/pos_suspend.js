// rm-pos-suspend: owner-only kill switch. Set the rm_pos_suspended default (bench console) to blank every desk
// page; clear it to bring the POS back. The UI is blanked too, so flip it from the console, not the desk.
(() => {
	const sd = (window.frappe && frappe.boot && frappe.boot.sysdefaults) || {};
	if (!sd.rm_pos_suspended) return;
	document.documentElement.classList.add("rm-suspended");
	const paint = () => {
		if (document.querySelector(".rm-suspend-screen")) return;
		const s = document.createElement("div");
		s.className = "rm-suspend-screen";
		s.innerHTML = `<div class="rm-suspend-msg">
			<div class="rm-suspend-title">Something went wrong on our end</div>
			<div class="rm-suspend-sub">We're working on a fix. Please try again shortly.</div>
		</div>`;
		(document.body || document.documentElement).appendChild(s);
	};
	if (document.body) paint(); else document.addEventListener("DOMContentLoaded", paint);
})();
