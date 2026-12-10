import { strict as assert } from "node:assert";
import { test } from "node:test";
import { formatMoney, ruleWarnings, splitTerms, termKey } from "../static/discovery/alert-editor.js";

test("paste separates lines and pipes but preserves phrases", () => {
  assert.deepEqual(splitTerms(" Ciclo frio | 220 V\nLG Dual Inverter\r\n"), [
    "Ciclo frio", "220 V", "LG Dual Inverter",
  ]);
  assert.equal(termKey("CICLO FRÍO"), termKey("ciclo frio"));
  assert.equal(termKey("Wi-Fi"), termKey(" wi fi "));
  assert.equal(termKey("..."), "");
});

test("money keeps cents and distinguishes blank from zero", () => {
  for (const [input, result] of [
    ["", ""], ["0", "0,00"], ["0,01", "0,01"], ["R$  1.900,05", "1.900,05"],
    ["1999,9", "1.999,90"], ["1.900", "1.900,00"], ["R$ 9.999.999,99", "9.999.999,99"],
  ]) assert.equal(formatMoney(input), result);
  for (const input of ["-12", "1,234.15", "1.900.00", "12.50", "R$", "99999999999999999999"]) {
    assert.equal(formatMoney(input), null);
  }
});

test("conflict warnings use normalized exact terms and do not block viable alternatives", () => {
  assert.match(ruleWarnings(["CICLO FRÍO"], [], ["ciclo frio"])[0], /impede/);
  assert.match(ruleWarnings([], ["Usado", "220 V"], ["usado"])[0], /Alternativas também excluídas/);
  assert.match(ruleWarnings([], ["Usado"], ["usado"])[0], /Todas as alternativas/);
  assert.deepEqual(ruleWarnings([], ["inverter"], ["split inverter"]), []);
});
