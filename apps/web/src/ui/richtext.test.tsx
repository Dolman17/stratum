import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { RichText } from "./richtext";

const text = { type: "paragraph", content: [{ type: "text", text: "Words" }] };
const show = (content: object[]) => render(<RichText label="Body" value={{ type: "doc", content }} onChange={() => {}} />);

test("Quotation is offered in ordinary text", async () => {
  show([text]);
  expect(await screen.findByRole("button", { name: "Quotation" })).toBeEnabled();
});

test("Quotation is switched off inside a list, where it would do nothing", async () => {
  show([{ type: "bulletList", content: [{ type: "listItem", content: [text] }] }]);
  const button = await screen.findByRole("button", { name: "Quotation" });
  expect(button).toBeDisabled();
  expect(button).toHaveAttribute("title", "Quotation (not available inside a list)");
});
