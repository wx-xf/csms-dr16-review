"""DR-05: các mô-đun trong app/services không được phụ thuộc vòng.

Tính cả import đặt trong thân hàm, vì cách đó chỉ che vòng phụ thuộc.
"""
import ast
import unittest
from pathlib import Path

SERVICES = Path(__file__).resolve().parents[1] / "app" / "services"


def dependency_graph():
    modules = {p.stem: p for p in SERVICES.glob("*.py") if p.stem != "__init__"}
    graph = {}
    for name, path in modules.items():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        graph[name] = sorted({
            node.module for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module in modules
        })
    return graph


def find_cycle(graph):
    done, stack = set(), []

    def visit(name):
        if name in stack:
            return stack[stack.index(name):] + [name]
        if name in done:
            return None
        stack.append(name)
        for target in graph[name]:
            cycle = visit(target)
            if cycle:
                return cycle
        stack.pop()
        done.add(name)
        return None

    for name in sorted(graph):
        cycle = visit(name)
        if cycle:
            return cycle
    return None


class ServiceDependencyTests(unittest.TestCase):
    def test_services_have_no_import_cycle(self):
        cycle = find_cycle(dependency_graph())
        self.assertIsNone(cycle, "Phụ thuộc vòng: " + " -> ".join(cycle or []))


if __name__ == "__main__":
    unittest.main()
