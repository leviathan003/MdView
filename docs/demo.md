# mdview demo

Everything below renders inside the terminal: **bold**, *italic*, `code`, ~~strike~~, emoji :rocket:,
footnotes[^1], [links to other files](guide.md) and [jumps to a section](#mermaid-diagrams).

- [Formulas](#formulas)
- [Mermaid diagrams](#mermaid-diagrams)
- [Media](#media)
- [Tables and lists](#tables-and-lists)

> [!TIP]
> In the viewer, click a line of the contents above (or any `#link`) to scroll to it. `]` / `[` step through
> the sections, `1` … `4` jump straight to one.

## Formulas

Inline math sits in the text: Euler's identity $e^{i\pi} + 1 = 0$, Pythagoras $a^2 + b^2 = c^2$,
sets like $x \in \mathbb{R}^n$ and limits $\lim_{x \to 0} \frac{\sin x}{x} = 1$.

$$x = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a}$$

$$\sum_{i=1}^{n} i^2 = \frac{n(n+1)(2n+1)}{6} \qquad \int_{0}^{\infty} e^{-x^2} dx = \frac{\sqrt{\pi}}{2}$$

$$A = \begin{pmatrix} 1 & 2 & 3 \\ 4 & 5 & 6 \end{pmatrix} \qquad f(x) = \begin{cases} x^2 & x \geq 0 \\ -x & x < 0 \end{cases}$$

## Mermaid diagrams

```mermaid
flowchart TD
    A[Open README.md] --> B{Has diagrams?}
    B -->|yes| C[Draw them]
    B -->|no| D[Render text]
    C --> E((Done))
    D --> E
```

```mermaid
sequenceDiagram
    participant U as You
    participant M as mdview
    U->>M: cat README.md
    M-->>U: rendered markdown
    U->>M: mdview README.md
    loop every click
        M->>M: scroll to the heading
    end
```

```mermaid
pie title Where the time goes
    "Reading docs" : 45
    "Writing code" : 35
    "Meetings" : 20
```

```mermaid
classDiagram
    Shape <|-- Circle
    Shape <|-- Square
    Shape : +area() float
    class Circle {
      +float r
    }
    class Square {
      +float side
    }
```

## Media

![A generated sunset](assets/sunset.png)

<video src="assets/clip.mp4"></video>

![chime](assets/chime.wav)

## Tables and lists

| Feature        | Where          | Score |
|----------------|----------------|------:|
| Formulas       | inline + block |  9.5  |
| Mermaid        | 13 diagram types | 9 |
| Images         | real pixels in mdterm | 10 |

- [x] task lists
- [ ] still to do
  - nested items

<details>
<summary>HTML details blocks</summary>

open by default in the terminal

</details>

[^1]: Footnotes are numbered like on GitHub.
