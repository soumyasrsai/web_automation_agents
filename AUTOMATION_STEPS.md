# Automation Test Steps — Swag Labs (SauceDemo)

**Website:** https://www.saucedemo.com/

---

## Test Flow Overview

| # | Page | Steps |
|---|------|-------|
| 1 | Login Page | Login with credentials |
| 2 | Products Page | Find & click "Sauce Labs Onesie" |
| 3 | Onesie Product Page | Add to cart, go back |
| 4 | Products Page | Find & click "Sauce Labs Backpack" |
| 5 | Backpack Product Page | Add to cart, go back |
| 6 | Products Page | Click cart icon |
| 7 | Cart Page | Click Checkout |
| 8 | Checkout Info Page | Enter details, continue |
| 9 | Checkout Confirm Page | Finish, logout, verify login page |

---

## Page-by-Page Steps

### 1. LoginPage `/`

**Test Data:**
```json
{
  "username": "standard_user",
  "password": "secret_sauce"
}
```

**Steps:**
1. Navigate to `https://www.saucedemo.com/`
2. Enter username in the username field.
3. Enter password in the password field.
4. Click on the **"Login"** button.

---

### 2. ProductsListPage — Select Onesie

**Steps:**
1. Scroll up or down on the Products page.
2. Find the product **"Sauce Labs Onesie"**.
3. Click on the product name **"Sauce Labs Onesie"**.

---

### 3. SauceLabsOnesiePage

**Steps:**
1. Click on the **"Add to cart"** button.
2. Click on the **"Back to products"** button.

---

### 4. ProductsSelectBackpack — Select Backpack

**Steps:**
1. Scroll down and then scroll up on the Products page.
2. Find the product **"Sauce Labs Backpack"**.
3. Click on the product name **"Sauce Labs Backpack"**.

---

### 5. SauceLabsBackpackPage

**Steps:**
1. Click on the **"Add to cart"** button.
2. Click on the **"Back to products"** button.

---

### 6. ProductsGoToCart

**Steps:**
1. Click on the **cart icon** located at the top-right corner.

---

### 7. CartPage

**Steps:**
1. Click on the **"Checkout"** button.

---

### 8. CheckoutInfoPage

**Test Data:**
```json
{
  "first_name": "Soumya",
  "last_name": "Sahoo",
  "zip_postal_code": "751002"
}
```

**Steps:**
1. Enter First Name.
2. Enter Last Name.
3. Enter Zip/Postal Code.
4. Click on the **"Continue"** button.

---

### 9. CheckoutConfirmPage

**Steps:**
1. Click on the **"Finish"** button.
2. Click on the **"Back Home"** button.
3. Click on the **navigation menu** (three horizontal lines) at the top-left corner.
4. Click on the **"Logout"** button from the navigation menu.
5. Verify that the application navigates back to the **"Swag Labs"** login page.

---

## Configuration (Page Object JSON)

```json
[
  {
    "name": "LoginPage",
    "url_pattern": "/",
    "steps": [
      "Enter username.",
      "Enter password.",
      "Click on the \"Login\" button."
    ],
    "test_data": {
      "username": "standard_user",
      "password": "secret_sauce"
    }
  },
  {
    "name": "ProductsListPage",
    "url_pattern": "",
    "steps": [
      "Scroll up or down.",
      "Find the product \"Sauce Labs Onesie\".",
      "Click on the product name \"Sauce Labs Onesie\"."
    ],
    "test_data": {}
  },
  {
    "name": "SauceLabsOnesiePage",
    "url_pattern": "",
    "steps": [
      "Click on the \"Add to cart\" button.",
      "Click on the \"Back to products\" button."
    ],
    "test_data": {}
  },
  {
    "name": "ProductsSelectBackpack",
    "url_pattern": "",
    "steps": [
      "Scroll down and then scroll up.",
      "Find the product \"Sauce Labs Backpack\".",
      "Click on the product name \"Sauce Labs Backpack\"."
    ],
    "test_data": {}
  },
  {
    "name": "SauceLabsBackpackPage",
    "url_pattern": "",
    "steps": [
      "Click on the \"Add to cart\" button.",
      "Click on the \"Back to products\" button."
    ],
    "test_data": {}
  },
  {
    "name": "ProductsGoToCart",
    "url_pattern": "",
    "steps": [
      "Click on the cart icon located at the top-right corner."
    ],
    "test_data": {}
  },
  {
    "name": "CartPage",
    "url_pattern": "",
    "steps": [
      "Click on the \"Checkout\" button."
    ],
    "test_data": {}
  },
  {
    "name": "CheckoutInfoPage",
    "url_pattern": "",
    "steps": [
      "Enter First Name",
      "Enter Last Name",
      "Enter zip/postal code",
      "Click on the \"Continue\" button."
    ],
    "test_data": {
      "first_name": "Soumya",
      "last_name": "Sahoo",
      "zip_postal_code": "751002"
    }
  },
  {
    "name": "CheckoutConfirmPage",
    "url_pattern": "",
    "steps": [
      "Click on the \"Finish\" button.",
      "Click on the \"Back Home\" button.",
      "Click on the navigation menu (three horizontal lines) located at the top-left corner.",
      "Click on the \"Logout\" button from the navigation menu.",
      "Verify that the application navigates back to the \"Swag Labs\" login page."
    ],
    "test_data": {}
  }
]
```
