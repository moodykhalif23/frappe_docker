// rm-payment-notice: shown while the rm_payment_due default holds a time; clear it to take the bar down
$(() => {
	const due = ((frappe.boot || {}).sysdefaults || {}).rm_payment_due, end = due && new Date(due).getTime();
	if (!end || document.querySelector(".rm-notice")) return;
	const bar = $(`<div class="rm-notice" role="status"><div class="rm-notice-art"></div></div>`);
	$("body").addClass("rm-notice-on").append(bar);

	// the countdown is held back for a grace period; uncomment to show it again
	// bar.append(`<div class="rm-notice-clock">${frappe.utils.icon("alarm-clock", "md", "", "", "", true)} Due in <b></b></div>`);
	// const clock = bar.find(".rm-notice-clock"), b = clock.find("b");
	// const pad = (n) => String(n).padStart(2, "0");
	// const tick = () => {
	// 	const s = Math.floor((end - Date.now()) / 1000);
	// 	if (s <= 0) return clock.text("Payment overdue");
	// 	b.text(`${Math.floor(s / 86400)}d ${pad(Math.floor(s / 3600) % 24)}h ${pad(Math.floor(s / 60) % 60)}m ${pad(s % 60)}s`);
	// 	setTimeout(tick, 1000);
	// };
	// tick();
});
