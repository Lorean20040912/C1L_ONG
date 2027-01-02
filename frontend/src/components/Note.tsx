/** O notă care nu distrage: un asterisc; explicația apare la trecerea mouse-ului (sau la atingere). */
export function Note({ text }: { text: string }) {
  return (
    <sup className="note" title={text} tabIndex={0} aria-label={text} style={{ cursor: "help", color: "#888", marginLeft: 2 }}>
      *
    </sup>
  );
}
