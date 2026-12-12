import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Button, ErrorNotice, Pagination } from "./ui";
describe("workspace controls", () => {
  it("announces API errors accessibly", () => {
    render(<ErrorNotice error={new Error("Studio unavailable")} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Studio unavailable");
  });
  it("disables page controls at the boundary", () => {
    render(<Pagination page={0} total={1} onChange={() => {}} />);
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
  });
  it("preserves disabled actions", () => {
    render(<Button disabled>Save approval</Button>);
    expect(
      screen.getByRole("button", { name: "Save approval" }),
    ).toBeDisabled();
  });
});
