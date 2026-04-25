const products = [
  { id: 1, name: 'Milan Modular Sofa', price: 1299, category: 'Sofa' },
  { id: 2, name: 'Oslo Platform Bed', price: 999, category: 'Bed' },
  { id: 3, name: 'Nora Dining Table', price: 749, category: 'Table' },
  { id: 4, name: 'Arden Storage Cabinet', price: 589, category: 'Storage' },
  { id: 5, name: 'Luna Bouclé Sofa', price: 1490, category: 'Sofa' },
  { id: 6, name: 'Haven Nightstand Set', price: 320, category: 'Storage' },
];

const state = {
  category: 'all',
  cart: [],
};

const productGrid = document.getElementById('productGrid');
const categoryFilter = document.getElementById('categoryFilter');
const cartButton = document.getElementById('cartButton');
const closeCart = document.getElementById('closeCart');
const cartPanel = document.getElementById('cartPanel');
const cartItems = document.getElementById('cartItems');
const cartCount = document.getElementById('cartCount');
const cartTotal = document.getElementById('cartTotal');
const leadForm = document.getElementById('leadForm');
const leadMessage = document.getElementById('leadMessage');

function formatPrice(price) {
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    maximumFractionDigits: 0,
  }).format(price);
}

function filteredProducts() {
  if (state.category === 'all') return products;
  return products.filter((p) => p.category === state.category);
}

function renderProducts() {
  const list = filteredProducts();
  productGrid.innerHTML = '';

  if (!list.length) {
    productGrid.innerHTML = '<p>No products in this category yet.</p>';
    return;
  }

  list.forEach((product) => {
    const card = document.createElement('article');
    card.className = 'product';
    card.innerHTML = `
      <div class="product__image" aria-hidden="true"></div>
      <h3>${product.name}</h3>
      <p>${product.category}</p>
      <footer>
        <strong>${formatPrice(product.price)}</strong>
        <button class="btn" data-id="${product.id}">Add</button>
      </footer>
    `;

    card.querySelector('button').addEventListener('click', () => {
      state.cart.push(product);
      renderCart();
    });

    productGrid.appendChild(card);
  });
}

function renderCart() {
  cartItems.innerHTML = '';

  if (!state.cart.length) {
    cartItems.innerHTML = '<li>Your cart is empty.</li>';
  } else {
    state.cart.forEach((item) => {
      const row = document.createElement('li');
      row.innerHTML = `<span>${item.name}</span><strong>${formatPrice(item.price)}</strong>`;
      cartItems.appendChild(row);
    });
  }

  const total = state.cart.reduce((sum, item) => sum + item.price, 0);
  cartTotal.textContent = formatPrice(total);
  cartCount.textContent = String(state.cart.length);
}

categoryFilter.addEventListener('change', (event) => {
  state.category = event.target.value;
  renderProducts();
});

cartButton.addEventListener('click', () => {
  cartPanel.classList.add('open');
  cartPanel.setAttribute('aria-hidden', 'false');
});

closeCart.addEventListener('click', () => {
  cartPanel.classList.remove('open');
  cartPanel.setAttribute('aria-hidden', 'true');
});

leadForm.addEventListener('submit', (event) => {
  event.preventDefault();
  const email = new FormData(leadForm).get('email') || document.getElementById('email').value;
  leadMessage.textContent = `Thanks! We'll send recommendations to ${email}.`;
  leadForm.reset();
});

renderProducts();
renderCart();
