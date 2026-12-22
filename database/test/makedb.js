/**
 * NexusAI sales database: schema, seed data and integrity checks (MongoDB).
 *
 *   node test/makedb.js              create schema and load data (refuses if data already exists)
 *   node test/makedb.js --reset      drop the collections this script owns, then load again
 *   node test/makedb.js --verify     only run the integrity checks
 *   node test/makedb.js --dry-run    generate in memory and print counts/size, no database needed
 *
 * Settings come from database/.env or the environment: MONGODB_URI, MONGODB_DB, SCALE (order volume, default 1).
 *
 * All people, companies, brands and figures are fictional. The data is deterministic (seeded RNG).
 * Patterns deliberately planted so analysis has something real to find:
 *   - Oct-Dec festive peaks, slow Jan-Feb, busier weekends, about 18% yearly growth.
 *   - A 2021 second-wave slowdown (Apr-Jun 2021).
 *   - Jul-Sep 2026: the supplier "Voltline Components" stops delivering, so Electronics stocks out.
 *   - "Sonic Aurex Headphones" sold from Jun 2026 are returned far more often (defective batch).
 *   - The "Monsoon Mega Sale 2026" campaign spends the most and brings in little.
 */
'use strict';

const fs = require('fs');
const path = require('path');
const { MongoClient, ObjectId, Decimal128, BSON } = require('mongodb');

/* ------------------------------------------------------------------ config */

function loadEnv() {
  const file = path.join(__dirname, '..', '.env');
  if (!fs.existsSync(file)) return;
  for (const line of fs.readFileSync(file, 'utf8').split(/\r?\n/)) {
    const m = line.match(/^\s*([A-Z_]+)\s*=\s*(.*?)\s*$/);
    if (m && !process.env[m[1]]) process.env[m[1]] = m[2];
  }
}
loadEnv();

const ARGS = new Set(process.argv.slice(2));
const DB_NAME = process.env.MONGODB_DB || 'nexus_sales';
const SCALE = Number(process.env.SCALE || 1);
const SEED = 20260101;
const DAY = 86400000;
const START = Date.UTC(2021, 0, 1);
const END = Date.UTC(2026, 11, 22); // last day of data
const END_TS = END + DAY - 1;
const BATCH = 2000;

/* ------------------------------------------------------------------ helpers */

let rngState = SEED;
function rand() {
  rngState = (rngState + 0x6d2b79f5) | 0;
  let t = Math.imul(rngState ^ (rngState >>> 15), 1 | rngState);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
}
const int = (a, b) => a + Math.floor(rand() * (b - a + 1));
const pick = (arr) => arr[Math.floor(rand() * arr.length)];
const chance = (p) => rand() < p;
function weighted(items, weights) {
  let total = 0;
  for (const w of weights) total += w;
  let r = rand() * total;
  for (let i = 0; i < items.length; i++) if ((r -= weights[i]) <= 0) return items[i];
  return items[items.length - 1];
}
const gauss = (mean, sd) => mean + sd * Math.sqrt(-2 * Math.log(rand() || 1e-9)) * Math.cos(2 * Math.PI * rand());

// Money is handled in integer paise and stored as Decimal128 rupees, so totals always reconcile.
const money = (paise) => Decimal128.fromString((paise / 100).toFixed(2));

let oidCounter = 0;
function oid(ms) {
  const time = Math.floor(ms / 1000).toString(16).padStart(8, '0');
  return new ObjectId(time + (++oidCounter).toString(16).padStart(16, '0'));
}
const date = (ms) => new Date(ms);
const ym = (ms) => date(ms).toISOString().slice(0, 7);
const pad = (n, w = 6) => String(n).padStart(w, '0');

/* ------------------------------------------------------------------ schema */

// Compact schema language: 'string' | 'int' | 'decimal' | 'date' | 'bool' | 'objectId' | 'double'.
// A trailing '?' allows null, '|a|b' after 'string' is an enum, [spec] is an array, {..} a sub-document.
const TYPE = { string: 'string', int: 'int', decimal: 'decimal', date: 'date', bool: 'bool', objectId: 'objectId', double: 'number' };
function toSchema(spec) {
  if (Array.isArray(spec)) return { bsonType: 'array', items: toSchema(spec[0]) };
  if (typeof spec === 'object') {
    const properties = {};
    for (const [k, v] of Object.entries(spec)) properties[k] = toSchema(v);
    return { bsonType: 'object', required: Object.keys(spec), properties, additionalProperties: false };
  }
  const [head, ...values] = spec.split('|');
  const nullable = head.endsWith('?');
  const base = TYPE[head.replace('?', '')];
  const out = { bsonType: nullable ? [base, 'null'] : base };
  if (values.length) out.enum = nullable ? [...values, null] : values;
  if (base === 'int' || base === 'decimal') out.minimum = 0;
  return out;
}

const CHANNELS = ['web', 'mobile_app', 'marketplace', 'retail_store', 'b2b'];
const REGION_NAMES = ['North', 'South', 'East', 'West', 'Central'];
const ORDER_STATUS = ['pending', 'processing', 'shipped', 'delivered', 'cancelled', 'returned', 'partially_returned'];

const SCHEMA = {
  regions: { _id: 'objectId', code: 'string', name: 'string', states: ['string'] },
  warehouses: { _id: 'objectId', code: 'string', name: 'string', city: 'string', region: 'string', capacityUnits: 'int', openedOn: 'date' },
  stores: { _id: 'objectId', code: 'string', name: 'string', city: 'string', region: 'string', warehouseId: 'objectId', areaSqft: 'int', openedOn: 'date', isActive: 'bool' },
  employees: { _id: 'objectId', code: 'string', fullName: 'string', email: 'string', role: 'string', department: 'string', storeId: 'objectId?', region: 'string', managerId: 'objectId?', monthlySalary: 'decimal', hiredOn: 'date', isActive: 'bool' },
  categories: { _id: 'objectId', code: 'string', name: 'string', gstRatePct: 'int', description: 'string' },
  brands: { _id: 'objectId', name: 'string', country: 'string' },
  suppliers: { _id: 'objectId', code: 'string', name: 'string', city: 'string', country: 'string', categoryId: 'objectId', leadTimeDays: 'int', rating: 'double', paymentTermsDays: 'int', isActive: 'bool' },
  products: { _id: 'objectId', sku: 'string', name: 'string', categoryId: 'objectId', categoryName: 'string', brand: 'string', supplierId: 'objectId', listPrice: 'decimal', unitCost: 'decimal', gstRatePct: 'int', warrantyMonths: 'int', tags: ['string'], launchedOn: 'date', avgRating: 'double?', reviewCount: 'int', isActive: 'bool' },
  customers: {
    _id: 'objectId', code: 'string', fullName: 'string', email: 'string', phone: 'string', segment: 'string|consumer|premium|small_business|enterprise',
    address: { city: 'string', state: 'string', region: 'string', pincode: 'string' },
    signupDate: 'date', acquisitionChannel: 'string', marketingOptIn: 'bool',
    loyaltyTier: 'string|bronze|silver|gold|platinum', loyaltyPoints: 'int',
    stats: { orderCount: 'int', lifetimeValue: 'decimal', firstOrderAt: 'date?', lastOrderAt: 'date?' },
  },
  marketing_campaigns: { _id: 'objectId', code: 'string', name: 'string', channel: 'string', startDate: 'date', endDate: 'date', budget: 'decimal', spend: 'decimal', impressions: 'int', clicks: 'int' },
  coupons: { _id: 'objectId', code: 'string', campaignId: 'objectId', discountPct: 'int', minOrderValue: 'decimal', validFrom: 'date', validTo: 'date' },
  orders: {
    _id: 'objectId', orderNo: 'string', orderDate: 'date', customerId: 'objectId', customerSegment: 'string', city: 'string', region: 'string',
    channel: `string|${CHANNELS.join('|')}`, storeId: 'objectId?', warehouseId: 'objectId', salesRepId: 'objectId?', campaignId: 'objectId?', couponCode: 'string?',
    status: `string|${ORDER_STATUS.join('|')}`,
    items: [{ productId: 'objectId', sku: 'string', name: 'string', category: 'string', brand: 'string', quantity: 'int', unitPrice: 'decimal', unitCost: 'decimal', discount: 'decimal', tax: 'decimal', lineTotal: 'decimal' }],
    itemCount: 'int', unitCount: 'int',
    totals: { subtotal: 'decimal', discount: 'decimal', tax: 'decimal', shipping: 'decimal', grandTotal: 'decimal', cost: 'decimal', refunded: 'decimal' },
    paymentMethod: 'string|upi|card|netbanking|cod|wallet|credit_account', deliveredAt: 'date?', cancelledReason: 'string?',
  },
  payments: { _id: 'objectId', txnRef: 'string', orderId: 'objectId', customerId: 'objectId', method: 'string', gateway: 'string', amount: 'decimal', refundedAmount: 'decimal', status: 'string|pending|captured|failed|refunded|partially_refunded', attemptNo: 'int', createdAt: 'date' },
  shipments: { _id: 'objectId', trackingNo: 'string', orderId: 'objectId', warehouseId: 'objectId', carrier: 'string', status: 'string|packed|in_transit|delivered', shippedAt: 'date', promisedBy: 'date', deliveredAt: 'date?', isLate: 'bool', freightCost: 'decimal' },
  returns: { _id: 'objectId', rmaNo: 'string', orderId: 'objectId', customerId: 'objectId', productId: 'objectId', sku: 'string', category: 'string', quantity: 'int', reason: 'string', status: 'string|approved|rejected', refundAmount: 'decimal', restocked: 'bool', requestedAt: 'date' },
  reviews: { _id: 'objectId', productId: 'objectId', customerId: 'objectId', orderId: 'objectId', rating: 'int', title: 'string', comment: 'string', verifiedPurchase: 'bool', createdAt: 'date' },
  support_tickets: { _id: 'objectId', ticketNo: 'string', customerId: 'objectId', orderId: 'objectId', category: 'string', priority: 'string|low|medium|high|urgent', status: 'string|open|in_progress|resolved|closed', assignedTo: 'objectId', createdAt: 'date', resolvedAt: 'date?', csatScore: 'int?' },
  purchase_orders: {
    _id: 'objectId', poNo: 'string', supplierId: 'objectId', warehouseId: 'objectId', orderedAt: 'date', expectedAt: 'date', receivedAt: 'date?', status: 'string|open|received',
    lines: [{ productId: 'objectId', sku: 'string', quantity: 'int', unitCost: 'decimal' }], totalCost: 'decimal',
  },
  inventory: { _id: 'objectId', productId: 'objectId', sku: 'string', warehouseId: 'objectId', onHand: 'int', onOrder: 'int', reorderPoint: 'int', avgDailySales: 'double', stockStatus: 'string|ok|low|out_of_stock', updatedAt: 'date' },
  stock_movements: { _id: 'objectId', productId: 'objectId', sku: 'string', warehouseId: 'objectId', month: 'string', opening: 'int', received: 'int', sold: 'int', returned: 'int', closing: 'int', lostSales: 'int' },
  expenses: { _id: 'objectId', month: 'string', date: 'date', region: 'string', storeId: 'objectId?', type: 'string|salaries|rent|utilities|marketing|logistics', amount: 'decimal' },
  sales_targets: { _id: 'objectId', month: 'string', storeId: 'objectId', region: 'string', targetAmount: 'decimal', actualAmount: 'decimal', achievementPct: 'double' },
  daily_sales: { _id: 'objectId', date: 'date', channel: 'string', region: 'string', orders: 'int', units: 'int', grossSales: 'decimal', discount: 'decimal', tax: 'decimal', revenue: 'decimal', cost: 'decimal' },
};

// [keys, options]
const INDEXES = {
  regions: [[{ code: 1 }, { unique: true }]],
  warehouses: [[{ code: 1 }, { unique: true }]],
  stores: [[{ code: 1 }, { unique: true }], [{ region: 1 }]],
  employees: [[{ code: 1 }, { unique: true }], [{ email: 1 }, { unique: true }], [{ storeId: 1, role: 1 }]],
  categories: [[{ code: 1 }, { unique: true }], [{ name: 1 }, { unique: true }]],
  brands: [[{ name: 1 }, { unique: true }]],
  suppliers: [[{ code: 1 }, { unique: true }]],
  products: [[{ sku: 1 }, { unique: true }], [{ categoryId: 1, listPrice: 1 }], [{ supplierId: 1 }], [{ name: 'text', brand: 'text', tags: 'text' }]],
  customers: [[{ code: 1 }, { unique: true }], [{ email: 1 }, { unique: true }], [{ 'address.region': 1, segment: 1 }], [{ signupDate: 1 }], [{ 'stats.lifetimeValue': -1 }]],
  marketing_campaigns: [[{ code: 1 }, { unique: true }], [{ startDate: 1 }]],
  coupons: [[{ code: 1 }, { unique: true }]],
  orders: [[{ orderNo: 1 }, { unique: true }], [{ orderDate: -1 }], [{ customerId: 1, orderDate: -1 }], [{ status: 1, orderDate: -1 }], [{ region: 1, channel: 1, orderDate: -1 }], [{ 'items.productId': 1, orderDate: -1 }], [{ storeId: 1, orderDate: -1 }, { partialFilterExpression: { storeId: { $type: 'objectId' } } }]],
  payments: [[{ txnRef: 1 }, { unique: true }], [{ orderId: 1 }], [{ status: 1, createdAt: -1 }]],
  shipments: [[{ trackingNo: 1 }, { unique: true }], [{ orderId: 1 }, { unique: true }], [{ carrier: 1, shippedAt: -1 }]],
  returns: [[{ rmaNo: 1 }, { unique: true }], [{ orderId: 1 }], [{ productId: 1, requestedAt: -1 }]],
  reviews: [[{ productId: 1, createdAt: -1 }], [{ orderId: 1, productId: 1 }, { unique: true }]],
  support_tickets: [[{ ticketNo: 1 }, { unique: true }], [{ status: 1, priority: 1 }], [{ customerId: 1 }]],
  purchase_orders: [[{ poNo: 1 }, { unique: true }], [{ supplierId: 1, orderedAt: -1 }]],
  inventory: [[{ productId: 1, warehouseId: 1 }, { unique: true }], [{ stockStatus: 1 }]],
  stock_movements: [[{ productId: 1, warehouseId: 1, month: 1 }, { unique: true }], [{ month: 1 }]],
  expenses: [[{ month: 1, region: 1, type: 1 }]],
  sales_targets: [[{ storeId: 1, month: 1 }, { unique: true }]],
  daily_sales: [[{ date: 1, channel: 1, region: 1 }, { unique: true }]],
};

const VIEWS = {
  v_order_lines: {
    on: 'orders',
    pipeline: [
      { $unwind: '$items' },
      { $project: { _id: 0, orderNo: 1, orderDate: 1, status: 1, channel: 1, region: 1, city: 1, customerId: 1, storeId: 1, productId: '$items.productId', sku: '$items.sku', product: '$items.name', category: '$items.category', brand: '$items.brand', quantity: '$items.quantity', discount: '$items.discount', lineTotal: '$items.lineTotal', cost: { $multiply: ['$items.unitCost', '$items.quantity'] } } },
    ],
  },
  v_monthly_sales: {
    on: 'daily_sales',
    pipeline: [
      { $group: { _id: { $dateToString: { format: '%Y-%m', date: '$date' } }, orders: { $sum: '$orders' }, units: { $sum: '$units' }, revenue: { $sum: '$revenue' }, cost: { $sum: '$cost' }, discount: { $sum: '$discount' }, tax: { $sum: '$tax' } } },
      { $project: { _id: 0, month: '$_id', orders: 1, units: 1, revenue: 1, cost: 1, discount: 1, tax: 1, grossProfit: { $subtract: [{ $subtract: ['$revenue', '$tax'] }, '$cost'] } } },
      { $sort: { month: 1 } },
    ],
  },
};

/* ------------------------------------------------------------------ reference data */

const REGIONS = {
  North: { states: { Delhi: ['New Delhi'], Rajasthan: ['Jaipur', 'Udaipur'], 'Uttar Pradesh': ['Lucknow', 'Noida'], Punjab: ['Ludhiana'] }, weight: 0.24 },
  South: { states: { Karnataka: ['Bengaluru', 'Mysuru'], 'Tamil Nadu': ['Chennai', 'Coimbatore'], Telangana: ['Hyderabad'], Kerala: ['Kochi'] }, weight: 0.29 },
  East: { states: { 'West Bengal': ['Kolkata'], Odisha: ['Bhubaneswar'], Assam: ['Guwahati'], Bihar: ['Patna'] }, weight: 0.13 },
  West: { states: { Maharashtra: ['Mumbai', 'Pune', 'Nagpur'], Gujarat: ['Ahmedabad', 'Surat'], Goa: ['Panaji'] }, weight: 0.26 },
  Central: { states: { 'Madhya Pradesh': ['Indore', 'Bhopal'], Chhattisgarh: ['Raipur'] }, weight: 0.08 },
};

// name, code, GST %, warranty months, price range (rupees), description, brands, product types
const CATALOG = [
  ['Electronics', 'ELEC', 18, 12, [499, 14999], 'Audio, wearables and smart devices', ['Sonic', 'Voltix', 'Lumora'], ['Earbuds', 'Headphones', 'Smartwatch', 'Bluetooth Speaker', 'Power Bank', 'Fast Charger', 'Action Camera', 'Smart Bulb', 'Keyboard']],
  ['Home & Kitchen', 'HOME', 12, 12, [299, 8999], 'Cookware and appliances', ['Ember', 'Nestwell', 'Crisp'], ['Non-stick Pan', 'Air Fryer', 'Coffee Maker', 'Pressure Cooker', 'Knife Set', 'Mixer Grinder', 'Water Bottle', 'Table Fan']],
  ['Fashion', 'FASH', 5, 0, [399, 3999], 'Apparel, footwear and accessories', ['Threadly', 'Urban Loom', 'Stride'], ['Cotton Tee', 'Jeans', 'Sneakers', 'Rain Jacket', 'Kurta', 'Leather Belt', 'Backpack', 'Hoodie']],
  ['Beauty & Personal Care', 'BEAU', 18, 0, [199, 1999], 'Skincare, haircare and grooming', ['Glowleaf', 'Purely'], ['Vitamin C Serum', 'Aloe Gel', 'Shampoo', 'Sunscreen', 'Lipstick', 'Grooming Kit', 'Face Mist']],
  ['Sports & Outdoors', 'SPRT', 12, 6, [249, 9999], 'Fitness equipment and outdoor gear', ['Peakform', 'Ridgeline'], ['Yoga Mat', 'Dumbbell Set', 'Trekking Poles', 'Cricket Bat', 'Camping Tent', 'Skipping Rope', 'Sports Bottle']],
  ['Books & Stationery', 'BOOK', 5, 0, [99, 1299], 'Books and office supplies', ['Inkwell', 'Paperkite'], ['Notebook', 'Gel Pen Pack', 'Desk Planner', 'Watercolour Set', 'Business Handbook', 'Novel']],
  ['Grocery & Gourmet', 'GROC', 5, 0, [99, 999], 'Packaged foods and beverages', ['Harvest Lane', 'Spicetrail'], ['Green Tea', 'Coffee Beans', 'Dry Fruit Mix', 'Honey', 'Spice Box', 'Granola']],
  ['Toys & Baby', 'TOYS', 12, 3, [149, 2999], 'Toys, games and baby care', ['Tinkerjoy', 'Cuddlecot'], ['Building Blocks', 'Board Game', 'Soft Toy', 'RC Car', 'Puzzle', 'Baby Carrier']],
];
const VARIANTS = ['Aurex', 'Nova', 'Prime'];
const FIRST = ['Aarav', 'Diya', 'Kabir', 'Ananya', 'Vihaan', 'Isha', 'Arjun', 'Meera', 'Rohan', 'Sara', 'Aditya', 'Kavya', 'Ishaan', 'Riya', 'Dev', 'Nisha', 'Karan', 'Pooja', 'Yash', 'Tara', 'Neel', 'Zoya', 'Rahul', 'Leela', 'Farhan', 'Sneha', 'Manav', 'Priya', 'Harsh', 'Anika'];
const LAST = ['Sharma', 'Iyer', 'Patel', 'Reddy', 'Das', 'Khan', 'Mehta', 'Nair', 'Singh', 'Gupta', 'Bose', 'Pillai', 'Joshi', 'Rao', 'Kapoor', 'Menon', 'Verma', 'Chopra', 'Fernandes', 'Kulkarni', 'Ghosh', 'Bhat'];
const CARRIERS = ['SwiftShip', 'BlueCrate', 'IndiaParcel', 'RapidRoute'];

/* ------------------------------------------------------------------ generation */

/** Builds all data and hands each document to emit(collection, doc). */
async function generate(emit) {
  const region = {}, warehouses = [], stores = [], employees = [], categories = [], suppliers = [], products = [];
  const refs = []; // small reference docs, emitted at the end once their aggregates are final

  for (const name of REGION_NAMES) {
    region[name] = { _id: oid(START), code: name.slice(0, 2).toUpperCase(), name, states: Object.keys(REGIONS[name].states) };
    refs.push(['regions', region[name]]);
  }
  const citiesOf = (r) => Object.entries(REGIONS[r].states).flatMap(([state, cities]) => cities.map((city) => ({ city, state })));

  [['Bhiwandi', 'West'], ['Hoskote', 'South'], ['Gurugram', 'North'], ['Dankuni', 'East'], ['Indore', 'Central']].forEach(([city, r], i) => {
    const w = { _id: oid(START), code: `WH-${i + 1}`, name: `${city} Fulfilment Centre`, city, region: r, capacityUnits: int(40, 90) * 1000, openedOn: date(Date.UTC(2019, i * 2, 1)) };
    warehouses.push(w);
    refs.push(['warehouses', w]);
  });
  const warehouseOf = Object.fromEntries(warehouses.map((w, i) => [w.region, i]));

  [['Delhi Saket', 'New Delhi', 'North', 2021], ['Jaipur', 'Jaipur', 'North', 2022], ['Bengaluru Indiranagar', 'Bengaluru', 'South', 2021], ['Chennai', 'Chennai', 'South', 2021], ['Hyderabad', 'Hyderabad', 'South', 2023], ['Kochi', 'Kochi', 'South', 2024],
    ['Mumbai Bandra', 'Mumbai', 'West', 2021], ['Pune', 'Pune', 'West', 2022], ['Ahmedabad', 'Ahmedabad', 'West', 2023], ['Kolkata', 'Kolkata', 'East', 2021], ['Guwahati', 'Guwahati', 'East', 2025], ['Indore', 'Indore', 'Central', 2022]]
    .forEach(([nm, city, r, year], i) => {
      const s = { _id: oid(START), code: `ST-${pad(i + 1, 3)}`, name: `Nexus Retail ${nm}`, city, region: r, warehouseId: warehouses[warehouseOf[r]]._id, areaSqft: int(12, 60) * 100, openedOn: date(Math.max(Date.UTC(year, 0, 1), START)), isActive: true };
      stores.push(s);
      refs.push(['stores', s]);
    });

  let empNo = 0;
  function employee(role, department, r, storeId, managerId, salary, hired) {
    const fullName = `${pick(FIRST)} ${pick(LAST)}`;
    empNo++;
    const e = { _id: oid(START), code: `EMP-${pad(empNo, 4)}`, fullName, email: `${fullName.toLowerCase().replace(' ', '.')}.${empNo}@nexus-retail.example`, role, department, storeId, region: r, managerId, monthlySalary: money(salary * 100), hiredOn: date(hired), isActive: chance(0.93) };
    employees.push(e);
    refs.push(['employees', e]);
    return e;
  }
  const head = employee('Head of Sales', 'Sales', 'West', null, null, 320000, START);
  const managers = {}, reps = {}, support = [], b2bReps = [];
  for (const r of REGION_NAMES) managers[r] = employee('Regional Manager', 'Sales', r, null, head._id, int(150, 210) * 1000, START);
  for (const s of stores) {
    const boss = employee('Store Manager', 'Sales', s.region, s._id, managers[s.region]._id, int(70, 110) * 1000, s.openedOn.getTime());
    reps[s.code] = Array.from({ length: int(5, 9) }, () => employee('Sales Associate', 'Sales', s.region, s._id, boss._id, int(22, 45) * 1000, s.openedOn.getTime() + int(0, 200) * DAY));
  }
  for (let i = 0; i < 8; i++) b2bReps.push(employee('Account Executive', 'B2B Sales', pick(REGION_NAMES), null, head._id, int(60, 120) * 1000, START + int(0, 300) * DAY));
  for (let i = 0; i < 15; i++) support.push(employee('Support Agent', 'Customer Support', pick(REGION_NAMES), null, head._id, int(28, 50) * 1000, START + int(0, 300) * DAY));

  /* catalog */
  let supNo = 0, prodNo = 0;
  const brandSeen = new Set();
  for (const [name, code, gst, warranty, [lo, hi], description, brands, types] of CATALOG) {
    const cat = { _id: oid(START), code, name, gstRatePct: gst, description };
    categories.push(cat);
    refs.push(['categories', cat]);
    const supNames = name === 'Electronics' ? ['Voltline Components', 'Northstar Trading'] : [`${brands[0]} Wholesale`, `${brands[brands.length - 1]} Distributors`];
    const catSuppliers = supNames.map((nm) => {
      supNo++;
      const s = { _id: oid(START), code: `SUP-${pad(supNo, 3)}`, name: nm, city: pick(['Bengaluru', 'Pune', 'Mumbai', 'Chennai', 'Tiruppur', 'New Delhi']), country: 'India', categoryId: cat._id, leadTimeDays: int(6, 18), rating: Math.round((3.4 + rand() * 1.5) * 10) / 10, paymentTermsDays: pick([15, 30, 45, 60]), isActive: true };
      suppliers.push(s);
      refs.push(['suppliers', s]);
      return s;
    });
    for (const b of brands) if (!brandSeen.has(b)) { brandSeen.add(b); refs.push(['brands', { _id: oid(START), name: b, country: 'India' }]); }
    types.forEach((type, t) => {
      const base = lo + rand() ** 2 * (hi - lo);
      const variants = int(2, 3);
      for (let v = 0; v < variants; v++) {
        prodNo++;
        const flagship = name === 'Electronics' && type === 'Headphones' && v === 0;
        const brand = flagship ? 'Sonic' : brands[(t + v) % brands.length];
        const price = Math.round((base * (1 + 0.28 * v)) / 10) * 10 - 1;
        const launched = flagship || prodNo % 7 ? Date.UTC(2019, 0, 1) + int(0, 600) * DAY : Date.UTC(int(2022, 2026), int(0, 9), 1);
        const supplier = name === 'Electronics' ? (flagship || chance(0.75) ? catSuppliers[0] : catSuppliers[1]) : pick(catSuppliers);
        products.push({
          doc: { _id: oid(Math.max(launched, START)), sku: `${code}-${pad(prodNo, 4)}`, name: `${brand} ${VARIANTS[v]} ${type}`, categoryId: cat._id, categoryName: name, brand, supplierId: supplier._id, listPrice: null, unitCost: null, gstRatePct: gst, warrantyMonths: warranty, tags: [type.toLowerCase(), name.toLowerCase(), v === 2 ? 'premium' : 'standard'], launchedOn: date(launched), avgRating: null, reviewCount: 0, isActive: true },
          basePrice: price * 100, costRatio: 0.5 + rand() * 0.22, weight: flagship ? 3.5 : 0.25 + rand() ** 2 * 2.5,
          supplier, category: name, flagship, launched, ratingSum: 0,
        });
      }
    });
  }
  // Prices rise about 4% a year.
  const priceAt = (p, ms) => Math.round((p.basePrice * 1.04 ** (date(ms).getUTCFullYear() - 2021)) / 100) * 100;
  for (const p of products) {
    p.doc.listPrice = money(priceAt(p, END));
    p.doc.unitCost = money(Math.round(priceAt(p, END) * p.costRatio));
    refs.push(['products', p.doc]); // same object, so review stats are filled in before it is written
  }

  /* campaigns and coupons */
  const campaigns = [];
  const PLAN = [['New Year Kickoff', 'email', 0, 1, 15, 2], ['Summer Essentials', 'social', 3, 10, 31, 4], ['Monsoon Mega Sale', 'search', 6, 1, 31, 5], ['Independence Week', 'influencer', 7, 8, 9, 3], ['Festive Bonanza', 'social', 9, 1, 45, 12], ['Year End Clearance', 'email', 11, 12, 20, 3]];
  let campNo = 0;
  for (let year = 2021; year <= 2026; year++) {
    for (const [nm, channel, month, day, length, lakh] of PLAN) {
      const start = Date.UTC(year, month, day);
      if (start > END) continue;
      const end = start + (length - 1) * DAY;
      const flop = nm === 'Monsoon Mega Sale' && year === 2026;
      const budget = Math.round(lakh * 100000 * 1.15 ** (year - 2021)) * (flop ? 3 : 1);
      const spent = Math.round(budget * (end > END ? (END - start) / (end - start) : 0.85 + rand() * 0.15));
      const impressions = spent * int(8, 14);
      campNo++;
      const c = { _id: oid(start), code: `CMP-${pad(campNo, 3)}`, name: `${nm} ${year}`, channel, startDate: date(start), endDate: date(end), budget: money(budget * 100), spend: money(spent * 100), impressions, clicks: Math.round(impressions * (flop ? 0.006 : 0.015 + rand() * 0.02)) };
      const pct = pick([5, 10, 15]);
      const coupon = { _id: oid(start), code: `${nm.split(' ')[0].toUpperCase()}${year}-${pct}`, campaignId: c._id, discountPct: pct, minOrderValue: money(pick([499, 999, 1499]) * 100), validFrom: date(start), validTo: date(end) };
      campaigns.push({ doc: c, coupon, start, end, flop });
      refs.push(['marketing_campaigns', c], ['coupons', coupon]);
    }
  }

  /* customers */
  const days = (END - START) / DAY + 1;
  const customerCount = Math.round(18000 * Math.min(1, Math.max(SCALE, 0.05)));
  const customers = [];
  for (let i = 0; i < customerCount; i++) {
    // ~2,500 customers exist before the first order day; the rest sign up over the six years.
    const signup = i < customerCount * 0.14 ? START - int(1, 500) * DAY : START + Math.floor(rand() ** 0.8 * (days - 1)) * DAY;
    customers.push({ signup });
  }
  customers.sort((a, b) => a.signup - b.signup);
  customers.forEach((c, i) => {
    const r = weighted(REGION_NAMES, REGION_NAMES.map((n) => REGIONS[n].weight));
    const { city, state } = pick(citiesOf(r));
    const first = pick(FIRST), last = pick(LAST);
    const segment = weighted(['consumer', 'premium', 'small_business', 'enterprise'], [0.76, 0.13, 0.085, 0.025]);
    Object.assign(c, {
      doc: {
        _id: oid(c.signup), code: `CUS-${pad(i + 1)}`, fullName: `${first} ${last}`, email: `${first}.${last}.${i + 1}@example.com`.toLowerCase(), phone: `+91-00000-${pad(i + 1, 5)}`, segment,
        address: { city, state, region: r, pincode: String(int(110000, 855999)) },
        signupDate: date(c.signup), acquisitionChannel: weighted(['organic', 'paid_search', 'social', 'referral', 'store_walk_in', 'marketplace'], [30, 20, 18, 12, 12, 8]), marketingOptIn: chance(0.7),
        loyaltyTier: 'bronze', loyaltyPoints: 0, stats: null,
      },
      region: r, city, segment,
      churnAt: chance(0.3) ? Math.max(c.signup, START) + int(90, 700) * DAY : Infinity,
      orders: 0, value: 0, first: null, last: null,
    });
  });
  let eligible = 0;
  function pickCustomer(day) {
    for (let tries = 0; ; tries++) {
      // Skewed choice: earlier customers buy more often (loyal base).
      const c = customers[Math.floor((chance(0.35) ? rand() ** 2.5 : rand()) * eligible)];
      if (c.churnAt >= day || tries > 6) return c;
    }
  }

  /* inventory */
  const stock = products.map((p) => warehouses.map(() => ({ onHand: Math.round(20 + p.weight * 25), onOrder: 0, avg: p.weight * 0.08, today: 0, month: null })));
  const arrivals = new Map(); // day -> [po]
  const restocks = new Map(); // day -> [[productIndex, warehouseIndex, qty]]
  const push = (map, key, value) => (map.get(key) || map.set(key, []).get(key)).push(value);
  const freshMonth = (s) => ({ opening: s.onHand, received: 0, sold: 0, returned: 0, lostSales: 0 });
  for (const row of stock) for (const s of row) s.month = freshMonth(s);

  async function closeMonth(day) {
    for (let p = 0; p < products.length; p++) {
      if (products[p].launched > day) continue;
      for (let w = 0; w < warehouses.length; w++) {
        const s = stock[p][w], m = s.month;
        await emit('stock_movements', { _id: oid(day), productId: products[p].doc._id, sku: products[p].doc.sku, warehouseId: warehouses[w]._id, month: ym(day), opening: m.opening, received: m.received, sold: m.sold, returned: m.returned, closing: s.onHand, lostSales: m.lostSales });
      }
    }
    for (const row of stock) for (const s of row) s.month = freshMonth(s);
  }

  let poNo = 0;
  const stockout = (day) => day >= Date.UTC(2026, 6, 1) && day <= Date.UTC(2026, 8, 30);
  async function writePO(po) {
    await emit('purchase_orders', po.doc);
  }
  async function reorder(day) {
    const bySupplier = new Map();
    products.forEach((p, pi) => {
      if (p.launched > day + 14 * DAY) return;
      if (p.supplier.name === 'Voltline Components' && day >= Date.UTC(2026, 5, 15) && day <= Date.UTC(2026, 8, 20)) return; // supply failure
      warehouses.forEach((_, wi) => {
        const s = stock[pi][wi];
        if (s.onHand + s.onOrder >= Math.max(10, s.avg * 30)) return;
        const qty = Math.ceil(Math.max(36, s.avg * 80) - s.onHand - s.onOrder);
        if (qty <= 0) return;
        const key = `${p.supplier.code}|${wi}`;
        if (!bySupplier.has(key)) bySupplier.set(key, { supplier: p.supplier, wi, lines: [] });
        bySupplier.get(key).lines.push({ pi, qty, cost: Math.round(priceAt(p, day) * p.costRatio) });
      });
    });
    for (const { supplier, wi, lines } of bySupplier.values()) {
      const lead = supplier.leadTimeDays + int(-2, 4);
      const arrive = day + Math.max(2, lead) * DAY;
      const done = arrive <= END;
      poNo++;
      const doc = {
        _id: oid(day), poNo: `PO-${pad(poNo)}`, supplierId: supplier._id, warehouseId: warehouses[wi]._id, orderedAt: date(day + 9 * 3600000), expectedAt: date(day + supplier.leadTimeDays * DAY),
        receivedAt: done ? date(arrive + 11 * 3600000) : null, status: done ? 'received' : 'open',
        lines: lines.map((l) => ({ productId: products[l.pi].doc._id, sku: products[l.pi].doc.sku, quantity: l.qty, unitCost: money(l.cost) })),
        totalCost: money(lines.reduce((a, l) => a + l.qty * l.cost, 0)),
      };
      for (const l of lines) stock[l.pi][wi].onOrder += l.qty;
      const po = { doc, wi, lines };
      if (done) push(arrivals, arrive, po);
      await writePO(po);
    }
  }

  /* day by day */
  const SEASON = [0.82, 0.84, 0.95, 0.98, 1.0, 0.94, 1.02, 1.04, 1.0, 1.35, 1.5, 1.22];
  const counters = { order: 0, txn: 0, ship: 0, rma: 0, ticket: 0 };
  const targets = new Map(); // store|month -> paise
  const logistics = new Map(); // region|month -> paise
  let daily = new Map();

  for (let day = START; day <= END; day += DAY) {
    const d = date(day), month = d.getUTCMonth();
    while (eligible < customers.length && customers[eligible].signup <= day) eligible++;

    for (const po of arrivals.get(day) || []) for (const l of po.lines) { const s = stock[l.pi][po.wi]; s.onHand += l.qty; s.onOrder -= l.qty; s.month.received += l.qty; }
    for (const [pi, wi, qty] of restocks.get(day) || []) { stock[pi][wi].onHand += qty; stock[pi][wi].month.returned += qty; }
    if (d.getUTCDay() === 1 || day === START) await reorder(day);

    const growth = 1.18 ** ((day - START) / (365 * DAY));
    const weekend = d.getUTCDay() === 0 || d.getUTCDay() === 6 ? 1.18 : 1;
    const wave = day >= Date.UTC(2021, 3, 1) && day <= Date.UTC(2021, 5, 15) ? 0.65 : 1;
    const live = campaigns.filter((c) => day >= c.start && day <= c.end);
    const lift = live.some((c) => !c.flop) ? 1.14 : live.length ? 1.01 : 1;
    const count = Math.max(1, Math.round(gauss(34 * SCALE * SEASON[month] * growth * weekend * wave * lift, 4 * Math.sqrt(SCALE))));
    const onSale = [], weights = [];
    products.forEach((p, i) => {
      if (p.launched > day) return;
      onSale.push(i);
      let w = p.weight;
      if (p.category === 'Fashion' && month >= 9) w *= 1.3;
      if (p.category === 'Sports & Outdoors' && (month === 0 || month === 4)) w *= 1.5;
      if (p.category === 'Electronics') w *= month >= 9 ? 1.7 : 1.25;
      weights.push(w);
    });

    const times = Array.from({ length: count }, () => day + int(6 * 3600, 23 * 3600 + 3599) * 1000).sort((a, b) => a - b);
    for (const at of times) {
      const c = pickCustomer(day);
      const business = c.segment === 'enterprise' || c.segment === 'small_business';
      const online = Math.min(1, (day - START) / (days * DAY)); // share of the app grows over time
      let channel = business && chance(0.6) ? 'b2b' : weighted(['web', 'mobile_app', 'marketplace', 'retail_store'], [34, 18 + 24 * online, 18, 24]);
      let store = null, rep = null;
      if (channel === 'retail_store') {
        const open = stores.filter((s) => s.region === c.region && s.openedOn.getTime() <= day);
        if (open.length) { store = pick(open); rep = pick(reps[store.code]); } else channel = 'web';
      }
      if (channel === 'b2b') rep = pick(b2bReps);
      const wi = warehouseOf[c.region];
      const campaign = live.length && chance(live[0].flop ? 0.07 : 0.34) ? live[0] : null;
      const age = (END - day) / DAY;

      let status;
      if (chance(0.052)) status = 'cancelled';
      else if (store) status = 'delivered';
      else if (age < 1) status = chance(0.6) ? 'pending' : 'processing';
      else if (age < 3) status = chance(0.5) ? 'processing' : 'shipped';
      else if (age < 6) status = chance(0.45) ? 'shipped' : 'delivered';
      else status = 'delivered';

      const lineCount = weighted([1, 2, 3, 4, 5], [52, 27, 13, 6, 2]);
      const chosen = new Set();
      const lines = [];
      for (let n = 0; n < lineCount; n++) {
        const pi = weighted(onSale, weights);
        if (chosen.has(pi)) continue;
        chosen.add(pi);
        const p = products[pi], s = stock[pi][wi];
        const qty = channel === 'b2b' ? int(2, c.segment === 'enterprise' ? 10 : 5) : weighted([1, 2, 3], [82, 14, 4]);
        const starved = stockout(day) && p.supplier.name === 'Voltline Components' && chance(0.75);
        if (status !== 'cancelled') {
          if (starved || s.onHand < qty) { s.month.lostSales += qty; continue; }
          s.onHand -= qty; s.month.sold += qty; s.today += qty;
        }
        const unit = priceAt(p, day);
        const gross = unit * qty;
        const pct = (channel === 'b2b' ? 0.08 : weighted([0, 0.05, 0.1, 0.15], [62, 18, 14, 6])) + (campaign ? campaign.coupon.discountPct / 100 : 0);
        const discount = Math.round(gross * pct);
        const tax = Math.round(((gross - discount) * p.doc.gstRatePct) / 100);
        lines.push({ pi, p, qty, unit, cost: Math.round(unit * p.costRatio), gross, discount, tax, total: gross - discount + tax });
      }
      if (!lines.length) continue; // everything was out of stock: the sale is lost

      const sum = (f) => lines.reduce((a, l) => a + f(l), 0);
      const subtotal = sum((l) => l.gross), discount = sum((l) => l.discount), tax = sum((l) => l.tax);
      const shipping = store || channel === 'b2b' || subtotal - discount >= 99900 ? 0 : 4900;
      const grand = subtotal - discount + tax + shipping;
      const method = channel === 'b2b' ? weighted(['credit_account', 'netbanking', 'upi'], [55, 30, 15])
        : store ? weighted(['upi', 'card', 'cod', 'wallet'], [50, 30, 15, 5])
          : weighted(['upi', 'card', 'netbanking', 'cod', 'wallet'], [46, 25, 8, 14, 7]);

      const orderId = oid(at);
      const orderNo = `ORD-${d.getUTCFullYear()}-${pad(++counters.order, 7)}`;
      let deliveredAt = null, refunded = 0, returnedUnits = 0;

      if (status !== 'cancelled' && store) deliveredAt = at;
      if (!store && (status === 'shipped' || status === 'delivered')) {
        const shippedAt = Math.min(at + int(4, 40) * 3600000, END_TS);
        const promised = at + 5 * DAY;
        if (status === 'delivered') deliveredAt = Math.min(shippedAt + Math.round(Math.max(0.5, gauss(2.6, 1.4)) * DAY), END_TS);
        const trackingNo = `TRK${pad(++counters.ship, 9)}`;
        const freight = int(35, 140) * 100;
        await emit('shipments', { _id: oid(shippedAt), trackingNo, orderId, warehouseId: warehouses[wi]._id, carrier: pick(CARRIERS), status: status === 'delivered' ? 'delivered' : 'in_transit', shippedAt: date(shippedAt), promisedBy: date(promised), deliveredAt: deliveredAt ? date(deliveredAt) : null, isLate: (deliveredAt || END_TS) > promised, freightCost: money(freight) });
        const key = `${c.region}|${ym(day)}`;
        logistics.set(key, (logistics.get(key) || 0) + freight);
      }

      if (status === 'delivered') {
        for (const l of lines) {
          const defective = l.p.flagship && day >= Date.UTC(2026, 5, 1);
          const rate = defective ? 0.27 : l.p.category === 'Fashion' ? 0.085 : l.p.category === 'Electronics' ? 0.05 : 0.025;
          const when = deliveredAt + int(1, 14) * DAY;
          if (when <= END_TS && chance(rate)) {
            const reason = defective ? pick(['defective', 'defective', 'not_as_described'])
              : l.p.category === 'Fashion' ? pick(['wrong_size', 'wrong_size', 'changed_mind', 'not_as_described']) : pick(['defective', 'not_as_described', 'changed_mind', 'damaged_in_transit', 'late_delivery']);
            const approved = chance(0.9);
            const restocked = approved && reason !== 'defective' && reason !== 'damaged_in_transit';
            const refund = approved ? l.total : 0;
            if (approved) { refunded += refund; returnedUnits += l.qty; }
            if (restocked) push(restocks, when - (when % DAY) + DAY, [l.pi, wi, l.qty]);
            // a restock that would land after the last day is not applied to stock
            const applies = restocked && when - (when % DAY) + DAY <= END;
            await emit('returns', { _id: oid(when), rmaNo: `RMA-${pad(++counters.rma)}`, orderId, customerId: c.doc._id, productId: l.p.doc._id, sku: l.p.doc.sku, category: l.p.category, quantity: l.qty, reason, status: approved ? 'approved' : 'rejected', refundAmount: money(refund), restocked: applies, requestedAt: date(when) });
          }
          const reviewAt = deliveredAt + int(1, 20) * DAY;
          if (reviewAt <= END_TS && chance(defective ? 0.3 : 0.14)) {
            const rating = defective && chance(0.65) ? int(1, 2) : weighted([1, 2, 3, 4, 5], [4, 6, 13, 34, 43]);
            l.p.doc.reviewCount++;
            l.p.ratingSum += rating;
            const [title, comment] = pick({
              1: [['Very disappointed', 'Stopped working within days.'], ['Poor quality', 'Not worth the money.']],
              2: [['Below expectations', 'Build quality feels weak.'], ['Had issues', 'Works only some of the time.']],
              3: [['Average', 'Does the job, nothing special.'], ['Okay for the price', 'Decent but could be better.']],
              4: [['Good buy', 'Happy with the purchase.'], ['Nice product', 'Good quality, delivery was smooth.']],
              5: [['Excellent', 'Exceeded my expectations.'], ['Highly recommend', 'Great quality and value.']],
            }[rating]);
            await emit('reviews', { _id: oid(reviewAt), productId: l.p.doc._id, customerId: c.doc._id, orderId, rating, title, comment, verifiedPurchase: true, createdAt: date(reviewAt) });
          }
        }
      }

      const units = sum((l) => l.qty);
      if (refunded) status = returnedUnits === units ? 'returned' : 'partially_returned';

      /* payments */
      const gateway = method === 'cod' ? 'cash' : method === 'credit_account' ? 'invoice' : pick(['PayBridge', 'Razorline', 'UniPay']);
      const payment = (state, attempt, when, back) => emit('payments', { _id: oid(when), txnRef: `TXN${pad(++counters.txn, 9)}`, orderId, customerId: c.doc._id, method, gateway, amount: money(grand), refundedAmount: money(back), status: state, attemptNo: attempt, createdAt: date(when) });
      let attempt = 1;
      if (status === 'cancelled') {
        const paid = method !== 'cod' && chance(0.4);
        await payment(paid ? 'refunded' : 'failed', attempt, at, paid ? grand : 0);
      } else {
        if (gateway !== 'cash' && gateway !== 'invoice' && chance(0.035)) await payment('failed', attempt++, at, 0);
        const due = (method === 'cod' && !deliveredAt) || (method === 'credit_account' && age < 30);
        await payment(due ? 'pending' : refunded ? (refunded >= grand ? 'refunded' : 'partially_refunded') : 'captured', attempt, Math.min(at + 60000, END_TS), refunded);
      }

      const cost = sum((l) => l.cost * l.qty);
      await emit('orders', {
        _id: orderId, orderNo, orderDate: date(at), customerId: c.doc._id, customerSegment: c.segment, city: c.city, region: c.region,
        channel, storeId: store ? store._id : null, warehouseId: warehouses[wi]._id, salesRepId: rep ? rep._id : null, campaignId: campaign ? campaign.doc._id : null, couponCode: campaign ? campaign.coupon.code : null, status,
        items: lines.map((l) => ({ productId: l.p.doc._id, sku: l.p.doc.sku, name: l.p.doc.name, category: l.p.category, brand: l.p.doc.brand, quantity: l.qty, unitPrice: money(l.unit), unitCost: money(l.cost), discount: money(l.discount), tax: money(l.tax), lineTotal: money(l.total) })),
        itemCount: lines.length, unitCount: units,
        totals: { subtotal: money(subtotal), discount: money(discount), tax: money(tax), shipping: money(shipping), grandTotal: money(grand), cost: money(cost), refunded: money(refunded) },
        paymentMethod: method, deliveredAt: deliveredAt ? date(deliveredAt) : null,
        cancelledReason: status === 'cancelled' ? pick(['customer_request', 'payment_failed', 'out_of_stock', 'address_unserviceable']) : null,
      });

      /* roll-ups: cancelled orders never count as sales */
      if (status !== 'cancelled') {
        const net = grand - refunded;
        c.orders++; c.value += net; c.first ??= at; c.last = at;
        const key = `${channel}|${c.region}`;
        const row = daily.get(key) || { channel, region: c.region, orders: 0, units: 0, gross: 0, discount: 0, tax: 0, revenue: 0, cost: 0 };
        row.orders++; row.units += units; row.gross += subtotal; row.discount += discount; row.tax += tax; row.revenue += grand; row.cost += cost;
        daily.set(key, row);
        if (store) { const k = `${store.code}|${ym(day)}`; targets.set(k, (targets.get(k) || 0) + grand); }
      }

      if (chance(!store && deliveredAt && deliveredAt > at + 5 * DAY ? 0.18 : refunded ? 0.35 : 0.028)) {
        const created = Math.min(at + int(1, 8) * DAY, END_TS);
        const solvedAt = created + int(2, 96) * 3600000;
        const solved = solvedAt <= END_TS;
        await emit('support_tickets', { _id: oid(created), ticketNo: `TKT-${pad(++counters.ticket)}`, customerId: c.doc._id, orderId, category: refunded ? 'returns_refunds' : pick(['delivery_delay', 'product_quality', 'payment_issue', 'order_change', 'general_query']), priority: weighted(['low', 'medium', 'high', 'urgent'], [30, 45, 19, 6]), status: solved ? pick(['resolved', 'closed']) : pick(['open', 'in_progress']), assignedTo: pick(support)._id, createdAt: date(created), resolvedAt: solved ? date(solvedAt) : null, csatScore: solved && chance(0.6) ? weighted([1, 2, 3, 4, 5], [6, 8, 15, 36, 35]) : null });
      }
    }

    for (const row of stock) for (const s of row) { s.avg = s.avg * 0.96 + s.today * 0.04; s.today = 0; }
    for (const r of daily.values()) {
      await emit('daily_sales', { _id: oid(day), date: d, channel: r.channel, region: r.region, orders: r.orders, units: r.units, grossSales: money(r.gross), discount: money(r.discount), tax: money(r.tax), revenue: money(r.revenue), cost: money(r.cost) });
    }
    daily = new Map();
    if (date(day + DAY).getUTCDate() === 1 || day === END) await closeMonth(day);
    if (d.getUTCDate() === 1 && month === 0) process.stdout.write(`  generating ${d.getUTCFullYear()}...\n`);
  }

  /* closing snapshots */
  for (let p = 0; p < products.length; p++) {
    for (let w = 0; w < warehouses.length; w++) {
      const s = stock[p][w];
      const reorderPoint = Math.ceil(Math.max(10, s.avg * 30));
      await emit('inventory', { _id: oid(END), productId: products[p].doc._id, sku: products[p].doc.sku, warehouseId: warehouses[w]._id, onHand: s.onHand, onOrder: s.onOrder, reorderPoint, avgDailySales: Math.round(s.avg * 100) / 100, stockStatus: s.onHand === 0 ? 'out_of_stock' : s.onHand < reorderPoint ? 'low' : 'ok', updatedAt: date(END_TS) });
    }
  }
  for (const c of customers) {
    const spent = c.value / 100;
    c.doc.loyaltyTier = spent >= 100000 ? 'platinum' : spent >= 40000 ? 'gold' : spent >= 12000 ? 'silver' : 'bronze';
    c.doc.loyaltyPoints = Math.floor(spent / 100);
    c.doc.stats = { orderCount: c.orders, lifetimeValue: money(c.value), firstOrderAt: c.first ? date(c.first) : null, lastOrderAt: c.last ? date(c.last) : null };
    await emit('customers', c.doc);
  }
  for (const p of products) p.doc.avgRating = p.doc.reviewCount ? Math.round((p.ratingSum / p.doc.reviewCount) * 100) / 100 : null;
  for (const [collection, doc] of refs) await emit(collection, doc);

  /* monthly targets and operating expenses */
  const byCode = Object.fromEntries(stores.map((s) => [s.code, s]));
  for (const [key, actual] of targets) {
    const [code, m] = key.split('|');
    const target = Math.round((actual * Math.max(0.7, gauss(1.02, 0.13))) / 100000) * 100000 || 100000;
    await emit('sales_targets', { _id: oid(Date.parse(`${m}-01`)), month: m, storeId: byCode[code]._id, region: byCode[code].region, targetAmount: money(target), actualAmount: money(actual), achievementPct: Math.round((actual / target) * 1000) / 10 });
  }
  for (let y = 2021; y <= 2026; y++) {
    for (let m = 0; m < 12; m++) {
      const first = Date.UTC(y, m, 1);
      const label = ym(first);
      const expense = (r, storeId, type, paise) => emit('expenses', { _id: oid(first), month: label, date: date(first), region: r, storeId, type, amount: money(paise) });
      for (const s of stores) {
        if (s.openedOn.getTime() > first) continue;
        const staff = reps[s.code].length;
        await expense(s.region, s._id, 'salaries', Math.round((90000 + staff * 32000) * 1.07 ** (y - 2021)) * 100);
        await expense(s.region, s._id, 'rent', Math.round(s.areaSqft * 95 * 1.05 ** (y - 2021)) * 100);
        await expense(s.region, s._id, 'utilities', int(18, 55) * 100000);
      }
      for (const r of REGION_NAMES) {
        const spend = campaigns.filter((c) => ym(c.start) === label).reduce((a, c) => a + Number(c.doc.spend.toString()), 0);
        if (spend) await expense(r, null, 'marketing', Math.round(spend * REGIONS[r].weight * 100));
        const freight = logistics.get(`${r}|${label}`);
        if (freight) await expense(r, null, 'logistics', freight);
      }
    }
  }
}

/* ------------------------------------------------------------------ load */

async function prepare(db) {
  const existing = new Set((await db.listCollections({}, { nameOnly: true }).toArray()).map((c) => c.name));
  const ours = [...Object.keys(VIEWS), ...Object.keys(SCHEMA)].filter((n) => existing.has(n));
  if (ours.length) {
    if (!ARGS.has('--reset')) throw new Error(`Database "${db.databaseName}" already has: ${ours.join(', ')}. Run with --reset to rebuild it.`);
    for (const name of ours) await db.collection(name).drop();
    console.log(`Dropped ${ours.length} existing collections/views.`);
  }
  for (const [name, spec] of Object.entries(SCHEMA)) {
    await db.createCollection(name, { validator: { $jsonSchema: toSchema(spec) }, validationLevel: 'strict', validationAction: 'error' });
  }
  console.log(`Created ${Object.keys(SCHEMA).length} collections with schema validation.`);
}

async function seed(db) {
  await prepare(db);
  const buffers = {}, counts = {};
  const flush = async (name) => {
    const docs = buffers[name];
    if (!docs?.length) return;
    buffers[name] = [];
    try {
      await db.collection(name).insertMany(docs, { ordered: false });
    } catch (e) {
      const first = e.writeErrors?.[0];
      if (first) console.error(`Insert failed in ${name}:`, first.errmsg, JSON.stringify(first.err?.errInfo?.details)?.slice(0, 800));
      throw e;
    }
    const before = counts[name] || 0;
    counts[name] = before + docs.length;
    if (name === 'orders' && Math.floor(counts[name] / 20000) > Math.floor(before / 20000)) console.log(`  ${counts[name]} orders uploaded`);
  };
  console.log('Generating and uploading (this takes a few minutes)...');
  await generate(async (name, doc) => {
    (buffers[name] ||= []).push(doc);
    if (buffers[name].length >= BATCH) await flush(name);
  });
  for (const name of Object.keys(buffers)) await flush(name);

  console.log('Building indexes...');
  for (const [name, list] of Object.entries(INDEXES)) {
    await db.collection(name).createIndexes(list.map(([key, options = {}]) => ({ key, ...options })));
  }
  for (const [name, view] of Object.entries(VIEWS)) await db.createCollection(name, { viewOn: view.on, pipeline: view.pipeline });
  console.log('Documents loaded:');
  console.table(counts);
}

/* ------------------------------------------------------------------ verify */

async function verify(db) {
  console.log('Running integrity checks...');
  const results = [];
  const check = (name, bad) => results.push({ check: name, result: bad === 0 ? 'PASS' : `FAIL (${bad})` });
  const countOf = async (coll, pipeline) => (await db.collection(coll).aggregate([...pipeline, { $count: 'n' }], { allowDiskUse: true }).toArray())[0]?.n || 0;
  const orphans = (coll, field, target) => countOf(coll, [
    { $match: { [field]: { $ne: null } } },
    { $group: { _id: `$${field}` } },
    { $lookup: { from: target, localField: '_id', foreignField: '_id', as: 'x' } },
    { $match: { x: { $size: 0 } } },
  ]);

  for (const [coll, field, target] of [['orders', 'customerId', 'customers'], ['orders', 'storeId', 'stores'], ['orders', 'salesRepId', 'employees'], ['orders', 'campaignId', 'marketing_campaigns'], ['payments', 'orderId', 'orders'], ['shipments', 'orderId', 'orders'], ['returns', 'orderId', 'orders'], ['reviews', 'productId', 'products'], ['inventory', 'productId', 'products'], ['purchase_orders', 'supplierId', 'suppliers']]) {
    check(`${coll}.${field} -> ${target}`, await orphans(coll, field, target));
  }

  const cents = (expr) => ({ $round: [expr, 2] });
  check('order total = subtotal - discount + tax + shipping', await countOf('orders', [{ $match: { $expr: { $ne: [cents('$totals.grandTotal'), cents({ $add: [{ $subtract: ['$totals.subtotal', '$totals.discount'] }, '$totals.tax', '$totals.shipping'] })] } } }]));
  check('order lines add up to order total', await countOf('orders', [{ $match: { $expr: { $ne: [cents({ $add: [{ $sum: '$items.lineTotal' }, '$totals.shipping'] }), cents('$totals.grandTotal')] } } }]));
  check('payment amount = order total', await countOf('payments', [{ $lookup: { from: 'orders', localField: 'orderId', foreignField: '_id', as: 'o' } }, { $unwind: '$o' }, { $match: { $expr: { $ne: ['$amount', '$o.totals.grandTotal'] } } }]));
  check('no order placed before customer signup', await countOf('orders', [{ $lookup: { from: 'customers', localField: 'customerId', foreignField: '_id', as: 'c' } }, { $unwind: '$c' }, { $match: { $expr: { $lt: ['$orderDate', '$c.signupDate'] } } }]));
  check('stock ledger balances every month', await countOf('stock_movements', [{ $match: { $expr: { $ne: ['$closing', { $subtract: [{ $add: ['$opening', '$received', '$returned'] }, '$sold'] }] } } }]));
  check('inventory matches last ledger closing', await countOf('inventory', [
    { $lookup: { from: 'stock_movements', let: { p: '$productId', w: '$warehouseId' }, pipeline: [{ $match: { $expr: { $and: [{ $eq: ['$productId', '$$p'] }, { $eq: ['$warehouseId', '$$w'] }] } } }, { $sort: { month: -1 } }, { $limit: 1 }], as: 'm' } },
    { $unwind: '$m' }, { $match: { $expr: { $ne: ['$onHand', '$m.closing'] } } },
  ]));

  const one = async (coll, pipeline) => (await db.collection(coll).aggregate(pipeline, { allowDiskUse: true }).toArray())[0];
  const fromOrders = await one('orders', [{ $match: { status: { $ne: 'cancelled' } } }, { $group: { _id: null, gross: { $sum: '$totals.grandTotal' }, net: { $sum: { $subtract: ['$totals.grandTotal', '$totals.refunded'] } } } }]);
  const fromDaily = await one('daily_sales', [{ $group: { _id: null, gross: { $sum: '$revenue' } } }]);
  const fromCustomers = await one('customers', [{ $group: { _id: null, net: { $sum: '$stats.lifetimeValue' } } }]);
  check('daily_sales revenue = orders revenue', String(fromOrders.gross) === String(fromDaily.gross) ? 0 : 1);
  check('customer lifetime value = orders net of refunds', String(fromOrders.net) === String(fromCustomers.net) ? 0 : 1);

  let rejected = 1;
  try {
    const r = await db.collection('orders').insertOne({ orderNo: 'INVALID' });
    await db.collection('orders').deleteOne({ _id: r.insertedId });
  } catch (e) {
    if (e.code === 121) rejected = 0;
  }
  check('schema validator rejects a bad order', rejected);
  console.table(results);

  console.log('Revenue by year (excluding cancelled orders):');
  const years = await db.collection('daily_sales').aggregate([{ $group: { _id: { $year: '$date' }, orders: { $sum: '$orders' }, revenue: { $sum: '$revenue' } } }, { $sort: { _id: 1 } }]).toArray();
  console.table(years.map((y) => ({ year: y._id, orders: y.orders, revenueCrore: +(Number(y.revenue.toString()) / 1e7).toFixed(2) })));

  const stats = await db.command({ dbStats: 1 });
  const mb = (n) => (n / 1048576).toFixed(0);
  console.log(`Size: data ${mb(stats.dataSize)} MB + indexes ${mb(stats.indexSize)} MB (on disk ${mb(stats.storageSize + stats.indexSize)} MB)`);
  if (results.some((r) => r.result !== 'PASS')) process.exitCode = 1;
}

/* ------------------------------------------------------------------ main */

async function dryRun() {
  const counts = {}, bytes = {};
  await generate(async (name, doc) => {
    counts[name] = (counts[name] || 0) + 1;
    bytes[name] = (bytes[name] || 0) + BSON.calculateObjectSize(doc);
  });
  console.table(Object.fromEntries(Object.keys(counts).map((n) => [n, { docs: counts[n], MB: +(bytes[n] / 1048576).toFixed(1) }])));
  console.log('Total data MB:', Math.round(Object.values(bytes).reduce((a, b) => a + b, 0) / 1048576));
}

async function main() {
  if (ARGS.has('--dry-run')) return dryRun();
  if (!process.env.MONGODB_URI) throw new Error('Set MONGODB_URI in database/.env (see .env.example).');
  const client = new MongoClient(process.env.MONGODB_URI, { serverSelectionTimeoutMS: 20000, appName: 'nexus-makedb', retryWrites: true, writeConcern: { w: 'majority' } });
  await client.connect();
  try {
    const db = client.db(DB_NAME);
    if (!ARGS.has('--verify')) await seed(db);
    await verify(db);
  } finally {
    await client.close();
  }
}

main().catch((e) => {
  console.error(`\nError: ${e.message}`);
  process.exit(1);
});
