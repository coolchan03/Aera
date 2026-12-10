// The company setup wizard's steps (redesign spec 22): what each step checks,
// which step a bad answer sends the person back to, and the review rows.
// Run with: node --test tests/js/setup_wizard.test.cjs
const assert = require('node:assert/strict');
const path = require('node:path');
const { test } = require('node:test');

const W = require(path.join(__dirname, '../../app/static/js/setup_wizard.js'));

const GOOD = {
  company_name: 'Harbor Light Bakery',
  company_email: '',
  operator_name: 'Pat Example',
  operator_email: 'pat@example.com',
  entity_label: 'Decide later',
  use_account_numbers: true,
  password: 'harbor-light-2026',
  password_confirm: 'harbor-light-2026',
  encrypt: false,
};

test('the wizard has four steps in order: company, accounting, security, review', () => {
  assert.deepEqual(W.STEPS.map((s) => s.id), ['company', 'accounting', 'security', 'review']);
});

test('a complete answer passes every step', () => {
  assert.equal(W.firstInvalidStep(GOOD), -1);
  for (let i = 0; i < W.STEPS.length; i++) assert.equal(W.validateStep(i, GOOD).ok, true);
});

test('company step needs a company name, the operator name and a valid operator email', () => {
  assert.equal(W.validateStep(0, { ...GOOD, company_name: '  ' }).field, 'company_name');
  assert.equal(W.validateStep(0, { ...GOOD, operator_name: '' }).field, 'operator_name');
  assert.equal(W.validateStep(0, { ...GOOD, operator_email: '' }).field, 'operator_email');
  assert.equal(W.validateStep(0, { ...GOOD, operator_email: 'pat@' }).field, 'operator_email');
});

test('company email is optional, but checked when given', () => {
  assert.equal(W.validateStep(0, { ...GOOD, company_email: '' }).ok, true);
  assert.equal(W.validateStep(0, { ...GOOD, company_email: 'books' }).field, 'company_email');
});

test('security step keeps the minimum password length and the confirm match', () => {
  const short = { ...GOOD, password: 'short', password_confirm: 'short' };
  assert.equal(W.validateStep(2, short).field, 'password');
  assert.match(W.validateStep(2, short).message, /at least 8 characters/);
  const mismatch = { ...GOOD, password_confirm: 'harbor-light-2027' };
  assert.equal(W.validateStep(2, mismatch).field, 'password_confirm');
  assert.equal(W.MIN_PASSWORD_LEN, 8);
});

test('a bad answer on an earlier step sends the person back to that step', () => {
  assert.equal(W.firstInvalidStep({ ...GOOD, operator_email: 'nope' }), 0);
  assert.equal(W.firstInvalidStep({ ...GOOD, password: 'x', password_confirm: 'x' }), 2);
});

test('accounting and review steps have nothing to refuse', () => {
  assert.equal(W.validateStep(1, {}).ok, true);
  assert.equal(W.validateStep(3, {}).ok, true);
});

test('summary shows every answer, with blanks as "Not given"', () => {
  const rows = Object.fromEntries(W.summary({ ...GOOD, company_email: '' }));
  assert.equal(rows['Company name'], 'Harbor Light Bakery');
  assert.equal(rows['Company email'], 'Not given');
  assert.equal(rows['Account numbers'], 'On');
  assert.equal(rows['Password'], 'Set');
  assert.equal(rows['Encryption'], 'Not encrypted');
  assert.equal(Object.fromEntries(W.summary({ ...GOOD, use_account_numbers: false }))['Account numbers'], 'Off');
  assert.equal(Object.fromEntries(W.summary({ ...GOOD, encrypt: true }))['Encryption'], 'This company file is encrypted');
});
