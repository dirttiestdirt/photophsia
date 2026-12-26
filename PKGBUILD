# Maintainer: Your Name <you@example.com>
# Replace YOURNAME in url=, publish a v1.1.0 tag on GitHub, then run `updpkgsums` and `makepkg -si`.
pkgname=photopsia
pkgver=1.1.0
pkgrel=1
pkgdesc='Glowing white audio visualizer for Wayland/Hyprland, powered by CAVA'
arch=('any')
url='https://github.com/YOURNAME/photopsia'
license=('MIT')
depends=('cava' 'gtk4' 'gtk4-layer-shell' 'python' 'python-gobject' 'python-cairo')
source=("$pkgname-$pkgver.tar.gz::$url/archive/refs/tags/v$pkgver.tar.gz")
sha256sums=('SKIP')

check() {
  cd "$pkgname-$pkgver"
  make check
}

package() {
  cd "$pkgname-$pkgver"
  make DESTDIR="$pkgdir" PREFIX=/usr install
}
