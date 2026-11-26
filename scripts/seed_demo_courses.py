"""Creates two demo courses (in English) so you can test the course screens.

    python scripts/seed_demo_courses.py http://127.0.0.1:8000 admin@example.com "YourPassword1"

Needs an ADMIN account. Courses that already exist (same code) are skipped. Nothing else is touched.
The lessons are sample content for testing: replace them with your real course material later.
"""
import json
import sys
import urllib.error
import urllib.request

BASE, EMAIL, PASSWORD = (sys.argv + ["", "", ""])[1:4]
if not (BASE and EMAIL and PASSWORD):
    sys.exit('Usage: python scripts/seed_demo_courses.py http://127.0.0.1:8000 admin@example.com "Password1"')
BASE = BASE.rstrip("/")
TOKEN = None


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    if TOKEN:
        request.add_header("Authorization", f"Bearer {TOKEN}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            return error.code, json.loads(raw)
        except Exception:
            return error.code, raw.decode(errors="replace")


COURSES = [
    {
        "code": "INF205",
        "title": "Database Systems",
        "description": "Learn how data is stored, organised and queried: the relational model, SQL, and the design rules that keep a database reliable.",
        "level": 2, "semester": 3, "credits": 6, "hours": 28,
        "department": "Computer Science", "category": "Core course", "teachers": ["Demo Instructor"],
        "modules": [
            {
                "title": "The relational model",
                "objectives": ["Explain what a database and a DBMS are", "Identify tables, rows, columns and keys", "Describe how tables relate to each other"],
                "lessons": [
                    {
                        "title": "What is a database?", "minutes": 12,
                        "summary": "A database stores organised data so many people can read and update it safely at the same time.",
                        "content": """## Why do we need databases?

Imagine the registrar's office of a university. It must store thousands of students, courses and exam results, and many people (staff, lecturers, students) need to read or change that data **at the same time**. A pile of spreadsheets quickly turns into a mess: duplicated names, conflicting versions, lost files.

A **database** is an organised collection of data. A **DBMS** (Database Management System) is the software that stores it and answers questions about it. PostgreSQL, MySQL and SQLite are popular DBMSs.

## What a DBMS gives you

- **Shared access:** many users work on the same data safely.
- **Integrity:** rules prevent wrong data, for example a grade above 20.
- **Speed:** indexes find one student among millions in milliseconds.
- **Recovery:** after a power cut, the data is not corrupted.

## Spreadsheet or database?

| Need | Spreadsheet | Database |
|------|-------------|----------|
| One person, small list | Great | More than needed |
| Many users at once | Risky | Designed for it |
| Rules on the data | Hard | Built in |
| Millions of rows | Slow | Fine |

> **Remember:** the database is the *data*; the DBMS is the *software* that manages it.
""",
                    },
                    {
                        "title": "Tables, keys and relationships", "minutes": 15,
                        "summary": "Data lives in tables. Keys identify each row and link tables together.",
                        "content": """## Tables, rows and columns

In the relational model, data is stored in **tables**. Each **row** is one record (one student) and each **column** is one attribute (the name, the matricule).

## Keys

- A **primary key** identifies each row uniquely. It can never be empty or repeated.
- A **foreign key** is a column that points to the primary key of another table. It is how tables are linked.

## Example: students and enrollments

```sql
CREATE TABLE student (
  id        SERIAL PRIMARY KEY,
  matricule TEXT UNIQUE NOT NULL,
  full_name TEXT NOT NULL
);

CREATE TABLE enrollment (
  student_id  INT REFERENCES student(id),
  course_code TEXT NOT NULL,
  grade       NUMERIC(4,2) CHECK (grade BETWEEN 0 AND 20),
  PRIMARY KEY (student_id, course_code)
);
```

One student can have **many** enrollments, but each enrollment belongs to **one** student. This is a *one-to-many* relationship, and the foreign key `student_id` expresses it.

1. The `CHECK` rule refuses a grade of 25.
2. The foreign key refuses an enrollment for a student who does not exist.
3. The composite primary key prevents enrolling twice in the same course.
""",
                    },
                ],
            },
            {
                "title": "SQL fundamentals",
                "objectives": ["Read data with SELECT", "Filter and sort results", "Combine tables with JOIN"],
                "lessons": [
                    {
                        "title": "SELECT, WHERE and ORDER BY", "minutes": 18,
                        "summary": "SELECT reads data, WHERE keeps only the rows you want, ORDER BY sorts them.",
                        "content": """## Reading data

`SELECT` chooses the columns, `FROM` chooses the table, `WHERE` filters the rows and `ORDER BY` sorts them.

```sql
SELECT full_name, matricule
FROM student
WHERE full_name LIKE 'A%'
ORDER BY full_name;
```

## Filtering with conditions

You can combine conditions with `AND`, `OR` and `NOT`:

```sql
SELECT course_code, grade
FROM enrollment
WHERE grade >= 10 AND course_code = 'INF205'
ORDER BY grade DESC
LIMIT 5;
```

| Clause | Purpose |
|--------|---------|
| `SELECT` | which columns to show |
| `FROM` | which table to read |
| `WHERE` | which rows to keep |
| `ORDER BY` | how to sort (`ASC` or `DESC`) |
| `LIMIT` | how many rows at most |

> **Tip:** write the query in the order you think about it (what, from where, which rows), and test it on a small table first.
""",
                    },
                    {
                        "title": "Joins", "minutes": 22,
                        "summary": "A JOIN combines rows from two tables using the keys that link them.",
                        "content": """## Why joins?

Student names live in `student`, grades live in `enrollment`. To see both together, we **join** the tables on the key that links them.

## INNER JOIN

Keeps only the rows that have a match on both sides.

```sql
SELECT s.full_name, e.course_code, e.grade
FROM student s
INNER JOIN enrollment e ON e.student_id = s.id;
```

## LEFT JOIN

Keeps **every** row from the left table, even without a match (the missing side is `NULL`).

```sql
SELECT s.full_name, e.course_code
FROM student s
LEFT JOIN enrollment e ON e.student_id = s.id;
```

## Finding what is missing

Combine `LEFT JOIN` with `IS NULL` to find students who are **not enrolled anywhere**:

```sql
SELECT s.full_name
FROM student s
LEFT JOIN enrollment e ON e.student_id = s.id
WHERE e.student_id IS NULL;
```

| Join | Rows returned |
|------|---------------|
| `INNER JOIN` | only matching rows |
| `LEFT JOIN` | all left rows, matches when they exist |
| `LEFT JOIN ... IS NULL` | left rows with **no** match |
""",
                    },
                ],
            },
            {
                "title": "Design and normalization",
                "objectives": ["Recognise redundancy and anomalies", "Apply the first three normal forms"],
                "lessons": [
                    {
                        "title": "Anomalies and why we normalize", "minutes": 15,
                        "summary": "Repeating the same fact in many rows leads to errors. Normalization removes the repetition.",
                        "content": """## One big table

Suppose everything is stored in a single table:

| student | course | lecturer | lecturer_office | grade |
|---------|--------|----------|-----------------|-------|
| Amina | INF205 | Dr. Ndi | B12 | 14 |
| Brice | INF205 | Dr. Ndi | B12 | 11 |
| Amina | MAT102 | Dr. Fouda | A03 | 16 |

The lecturer's office is written again on every row. This causes three kinds of **anomalies**:

1. **Update anomaly:** Dr. Ndi moves to office B14. You must change every row, and forgetting one creates a contradiction.
2. **Insertion anomaly:** you cannot record a new lecturer who has no student yet.
3. **Deletion anomaly:** deleting the only enrollment of Dr. Fouda also erases the fact that Dr. Fouda exists.

## The idea of normalization

Store **each fact once**, in the table where it belongs, and link tables with keys. The next lesson shows the three steps, called *normal forms*.
""",
                    },
                    {
                        "title": "From 1NF to 3NF", "minutes": 20,
                        "summary": "Each normal form removes one kind of redundancy: repeating groups, partial dependencies, then transitive dependencies.",
                        "content": """## The three normal forms

- **1NF:** every cell holds a single value. No lists inside a cell, no repeating columns.
- **2NF:** 1NF, and every non-key column depends on the **whole** key (not on only a part of a composite key).
- **3NF:** 2NF, and no non-key column depends on **another non-key column**.

## Worked example

Start from `enrollment(student_id, course_code, student_name, course_title, lecturer, lecturer_office, grade)` with key `(student_id, course_code)`.

1. **Partial dependencies (2NF).** `student_name` depends only on `student_id`, and `course_title` only on `course_code`. Move them out.
2. **Transitive dependency (3NF).** `lecturer_office` depends on `lecturer`, not on the key. Move it to its own table.

The result:

```sql
student(id, student_name)
lecturer(id, name, office)
course(code, title, lecturer_id)
enrollment(student_id, course_code, grade)
```

Now each fact is stored once: changing an office means changing **one** row.

> **Rule of thumb:** every non-key attribute must depend on *the key, the whole key, and nothing but the key*.
""",
                    },
                ],
            },
        ],
    },
    {
        "code": "INF301",
        "title": "Advanced Data Structures",
        "description": "Go beyond arrays and lists: search trees, heaps, hash tables and graphs, with the algorithms that make them fast.",
        "level": 3, "semester": 5, "credits": 5, "hours": 24,
        "department": "Computer Science", "category": "Core course", "teachers": ["Demo Instructor"],
        "modules": [
            {
                "title": "Trees",
                "objectives": ["Insert and search in a binary search tree", "Explain why balancing matters", "Name the four AVL rotations"],
                "lessons": [
                    {
                        "title": "Binary search trees", "minutes": 20,
                        "summary": "In a binary search tree, smaller keys go left and larger keys go right, so a search discards half the tree at each step.",
                        "content": """## The rule

A **binary search tree** (BST) stores keys so that, for every node, all keys in its left subtree are **smaller** and all keys in its right subtree are **larger**.

## Insert and search

```python
class Node:
    def __init__(self, key):
        self.key, self.left, self.right = key, None, None

def insert(root, key):
    if root is None:
        return Node(key)
    if key < root.key:
        root.left = insert(root.left, key)
    elif key > root.key:
        root.right = insert(root.right, key)
    return root

def search(root, key):
    while root and root.key != key:
        root = root.left if key < root.key else root.right
    return root
```

An **in-order traversal** (left, node, right) visits the keys in sorted order.

## Cost

| Shape of the tree | Search time |
|-------------------|-------------|
| Balanced (height about log n) | O(log n) |
| Degenerate, for example keys inserted in sorted order | O(n) |

The second row is the problem: inserting 1, 2, 3, 4, 5 in order builds a chain, as slow as a list. The next lesson fixes this.
""",
                    },
                    {
                        "title": "Balanced trees and AVL", "minutes": 22,
                        "summary": "An AVL tree rotates nodes after each change so its height always stays close to log n.",
                        "content": """## Balance factor

For each node, the **balance factor** is `height(left) - height(right)`. In an **AVL tree** it must always be **-1, 0 or 1**. After an insertion or deletion, if a node reaches 2 or -2, we repair it with a **rotation**.

## The four cases

| Case | Where the extra height is | Fix |
|------|---------------------------|-----|
| Left-Left | left child's left side | one right rotation |
| Right-Right | right child's right side | one left rotation |
| Left-Right | left child's right side | left rotation, then right rotation |
| Right-Left | right child's left side | right rotation, then left rotation |

## Why it matters

Rotations take constant time and keep the height at most about **1.44 log n**. So search, insert and delete are all **O(log n)** in the worst case, not only on average.

1. Insert like in a normal BST.
2. Walk back up and update heights.
3. At the first unbalanced node, apply the matching rotation.
""",
                    },
                ],
            },
            {
                "title": "Heaps and hashing",
                "objectives": ["Use a heap as a priority queue", "Explain collisions and how to handle them"],
                "lessons": [
                    {
                        "title": "Heaps and priority queues", "minutes": 18,
                        "summary": "A heap keeps the smallest (or largest) element at the top and is stored compactly in an array.",
                        "content": """## What is a heap?

A **min-heap** is a complete binary tree where every parent is **smaller or equal** to its children, so the minimum is always at the root. A **priority queue** (always serve the most urgent item first) is usually built on a heap.

## Stored in an array

With 0-based indexes, for the node at index `i`:

- parent: `(i - 1) // 2`
- left child: `2 * i + 1`
- right child: `2 * i + 2`

No pointers are needed, which saves memory.

## Operations

| Operation | Idea | Time |
|-----------|------|------|
| Insert | add at the end, move up while smaller than the parent | O(log n) |
| Extract minimum | take the root, move the last item to the root, move it down | O(log n) |
| Peek minimum | read the root | O(1) |
| Build from n items | heapify bottom-up | O(n) |

```python
import heapq

queue = []
for patient in [7, 3, 9, 1]:
    heapq.heappush(queue, patient)

print(heapq.heappop(queue))  # 1, the smallest value comes out first
```
""",
                    },
                    {
                        "title": "Hash tables", "minutes": 20,
                        "summary": "A hash table turns a key into an array position, giving constant-time lookups on average.",
                        "content": """## The idea

A **hash function** turns a key (a name, a matricule) into a number, and that number, modulo the array size, is the position where the value is stored. Lookups do not search: they jump straight to the position.

## Collisions

Two different keys can land on the same position. This is a **collision**, and it must be handled:

- **Chaining:** each position holds a small list of all the items that landed there.
- **Open addressing:** if the position is taken, probe the next ones (linear probing: try `+1`, `+2`, ...).

## Load factor

The **load factor** is `n / m` (items divided by positions). When it grows too high (typically above about 0.7 for open addressing), collisions multiply, so the table is **resized** and every item is rehashed.

| Operation | Average | Worst case |
|-----------|---------|------------|
| Search | O(1) | O(n) |
| Insert | O(1) | O(n) |
| Delete | O(1) | O(n) |

The worst case happens only when almost every key collides, which a good hash function and resizing make very unlikely.
""",
                    },
                ],
            },
            {
                "title": "Graphs",
                "objectives": ["Represent a graph in memory", "Traverse a graph with BFS and DFS"],
                "lessons": [
                    {
                        "title": "Representing graphs", "minutes": 15,
                        "summary": "A graph is a set of vertices and edges. We store it as an adjacency matrix or an adjacency list.",
                        "content": """## Vertices and edges

A **graph** is a set of **vertices** (cities, people, routers) connected by **edges** (roads, friendships, cables). Edges can be **directed** or **undirected**, and **weighted** or not.

## Two ways to store a graph

| | Adjacency matrix | Adjacency list |
|---|------------------|----------------|
| Memory | O(V²) | O(V + E) |
| Is there an edge u to v? | O(1) | O(degree of u) |
| List the neighbours of u | O(V) | O(degree of u) |
| Best for | dense graphs | sparse graphs |

Most real graphs (roads, social networks) are **sparse**, so the adjacency list is the usual choice.

```python
graph = {
    "Yaounde": ["Douala", "Bafoussam"],
    "Douala": ["Yaounde", "Bafoussam"],
    "Bafoussam": ["Yaounde", "Douala"],
}
```
""",
                    },
                    {
                        "title": "BFS and DFS", "minutes": 25,
                        "summary": "Breadth-first search explores level by level; depth-first search goes as deep as possible before backtracking.",
                        "content": """## Breadth-first search (BFS)

BFS visits the neighbours first, then the neighbours of neighbours. It uses a **queue**, and in an unweighted graph it finds the path with the **fewest edges**.

```python
from collections import deque

def bfs(graph, start):
    seen, order = {start}, []
    queue = deque([start])
    while queue:
        node = queue.popleft()
        order.append(node)
        for nxt in graph[node]:
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return order
```

## Depth-first search (DFS)

DFS follows one path as far as it can, then backtracks. It uses a **stack** (or recursion).

```python
def dfs(graph, node, seen=None):
    seen = set() if seen is None else seen
    seen.add(node)
    for nxt in graph[node]:
        if nxt not in seen:
            dfs(graph, nxt, seen)
    return seen
```

| | BFS | DFS |
|---|-----|-----|
| Data structure | queue | stack / recursion |
| Time with an adjacency list | O(V + E) | O(V + E) |
| Typical use | shortest path (unweighted) | cycle detection, topological order |
""",
                    },
                ],
            },
        ],
    },
]


def main():
    global TOKEN
    status, data = call("POST", "/auth/login", {"identifier": EMAIL, "password": PASSWORD})
    if status != 200:
        sys.exit(f"Login failed ({status}): {data}")
    TOKEN = data["access_token"]
    if data["user"]["role"] != "admin":
        sys.exit("This account is not an administrator. In pgAdmin run: UPDATE users SET role='admin' WHERE email='...';")

    for course in COURSES:
        status, created = call(
            "POST",
            "/courses",
            {
                "code": course["code"], "title": {"en": course["title"]}, "description": {"en": course["description"]},
                "category": course["category"], "department": course["department"], "level": course["level"],
                "semester": course["semester"], "credits": course["credits"], "hours": course["hours"], "teachers": course["teachers"],
            },
        )
        if status == 409:
            print(f"{course['code']}: already exists, skipped")
            continue
        if status != 201:
            sys.exit(f"{course['code']}: could not create ({status}): {created}")
        course_id = created["id"]
        lessons = 0
        for module in course["modules"]:
            status, made = call("POST", f"/courses/{course_id}/modules", {"title": {"en": module["title"]}, "objectives": {"en": module["objectives"]}})
            if status != 201:
                sys.exit(f"module '{module['title']}' failed ({status}): {made}")
            for lesson in module["lessons"]:
                status, done = call(
                    "POST",
                    f"/modules/{made['id']}/lessons",
                    {"title": {"en": lesson["title"]}, "summary": {"en": lesson["summary"]}, "content": {"en": lesson["content"]}, "duration_minutes": lesson["minutes"]},
                )
                if status != 201:
                    sys.exit(f"lesson '{lesson['title']}' failed ({status}): {done}")
                lessons += 1
        status, published = call("PATCH", f"/courses/{course_id}", {"is_published": True})
        print(f"{course['code']}: created with {len(course['modules'])} modules and {lessons} lessons, published={published['is_published'] if status == 200 else status}")


main()