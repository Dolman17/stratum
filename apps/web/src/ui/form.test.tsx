import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api";
import { ToastProvider } from "@/lib/data";
import { chord } from "@/screens/desktop-settings";
import { Diff } from "@/screens/document";
import { Form, FormBtn } from "./form";
import { Claims } from "./source";

const show = (ui: React.ReactNode) => render(<QueryClientProvider client={new QueryClient()}><ToastProvider>{ui}</ToastProvider></QueryClientProvider>);

it("asks for required fields before it saves", async () => {
  const save = vi.fn(async () => {});
  show(<Form action="Save task" save={save} fields={[{ name: "title", required: true }]} />);
  await userEvent.click(screen.getByRole("button", { name: "Save task" }));
  expect(save).not.toHaveBeenCalled();
  expect(screen.getByLabelText("Title")).toHaveAccessibleDescription("Enter title");
});

it("stores London times, clean money and lists", async () => {
  const save = vi.fn(async () => {});
  show(<Form action="Save" save={save} initial={{ at: "2026-07-01T09:00:00Z" }} fields={[{ name: "at", type: "datetime" }, { name: "pay", type: "money" }, { name: "tags", type: "tags" }]} />);
  await userEvent.type(screen.getByLabelText(/Pay/), "£1,234.50");
  await userEvent.type(screen.getByLabelText(/Tags/), "one, two ,");
  await userEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(save).toHaveBeenCalledWith({ at: "2026-07-01T09:00:00.000Z", pay: "1234.50", tags: ["one", "two"] });
});

it("puts the server's message beside the field and keeps what was typed", async () => {
  show(<FormBtn text="Add rate" title="Add a rate" action="Save rate" fields={[{ name: "amount", type: "money", required: true }]} save={async () => { throw new ApiError(422, "invalid", "Check the form", { amount: "Too large" }); }} />);
  await userEvent.click(screen.getByRole("button", { name: "Add rate" }));
  await userEvent.type(screen.getByLabelText("Amount"), "5");
  await userEvent.click(screen.getByRole("button", { name: "Save rate" }));
  expect(screen.getByLabelText("Amount")).toHaveAccessibleDescription("Too large");
  expect(screen.getByLabelText("Amount")).toHaveValue("5");
});

it("labels a claim with no source as unsupported", () => {
  show(<Claims items={[]} claims={[{ text: "The log was signed", kind: "fact", supported: false, citations: [] }]} />);
  expect(screen.getByText(/Unsupported/)).toBeVisible();
});

it("marks additions and removals with more than colour", () => {
  show(<Diff rows={[{ op: "changed", parts: [{ op: "same", text: "Meet on " }, { op: "removed", text: "3" }, { op: "added", text: "4" }] }]} />);
  expect(screen.getByText("3").tagName).toBe("DEL");
  expect(screen.getByText("4").tagName).toBe("INS");
});

it("reads a shortcut from the keys held down", () => {
  const e = { ctrlKey: true, altKey: true, shiftKey: false, metaKey: false };
  expect(chord({ ...e, code: "KeyR" })).toBe("Ctrl+Alt+R");
  expect(chord({ ...e, code: "ControlLeft" })).toBeNull();
  expect(chord({ ...e, ctrlKey: false, altKey: false, code: "KeyR" })).toBeNull();
});
