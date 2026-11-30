(() => {
 const sidebar = document.getElementById('portal-sidebar');
 if (!sidebar?.querySelector('.motivation-menu')) return;
 const admin = sidebar.querySelector('.portal-admin-panel');
 const hasActiveGroup = !!sidebar.querySelector('[data-motivation-menu][open]');
 const help = sidebar.querySelector('.motivation-menu-help');
 if (help) sidebar.append(help);
 if (admin) {
  admin.open = false;
  admin.name = 'motivation-sidebar';
  admin.open = !hasActiveGroup && !!admin.querySelector('[aria-current="page"]');
 }
 const groups = [...sidebar.querySelectorAll('[data-motivation-menu], .portal-admin-panel')];
 groups.forEach(group => group.addEventListener('toggle', () => {
  if (group.open) groups.forEach(other => { if (other !== group) other.open = false; });
 }));
})();
