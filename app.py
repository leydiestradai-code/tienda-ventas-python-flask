from flask import Flask, render_template, request, redirect, url_for, send_file
import sqlite3
import os
from datetime import datetime

app = Flask(__name__)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_NAME = os.path.join(BASE_DIR, "tienda.db")

# =========================================================================
# 1. MODELOS (Entidades de Objeto)
# =========================================================================

class Producto:
    def __init__(self, id, codigo, nombre, precio, costo, stock, stock_min, categoria, pasillo):
        self.id = id
        self.codigo = codigo
        self.nombre = nombre
        self.precio = precio
        self.costo = costo
        self.stock = stock
        self.stock_min = stock_min
        self.categoria = categoria
        self.pasillo = pasillo

    def tiene_stock_bajo(self):
        return self.stock <= self.stock_min

    def margen_unitario(self):
        return self.precio - self.costo

class Venta:
    def __init__(self, id, fecha, metodo_pago, total, dni, cliente_nombre):
        self.id = id
        self.fecha = fecha
        self.metodo_pago = metodo_pago
        self.total = total
        self.dni = dni
        self.cliente_nombre = cliente_nombre
        self.detalles = [] # Lista de objetos DetalleVenta

# =========================================================================
# 2. CAPA DE DATOS (Repositorios con POO)
# =========================================================================

class Database:
    @staticmethod
    def get_connection():
        conn = sqlite3.connect(DB_NAME)
        conn.row_factory = sqlite3.Row
        return conn

class ProductoRepository:
    def __init__(self):
        self.db = Database

    def _mapear_producto(self, row):
        return Producto(row['id'], row['codigo'], row['nombre'], row['precio'], 
                        row['costo'], row['stock'], row['stock_min'], 
                        row['categoria'], row['pasillo'])

    def obtener_todos(self):
        conn = self.db.get_connection()
        rows = conn.execute("SELECT * FROM productos").fetchall()
        conn.close()
        return [self._mapear_producto(r) for r in rows]

    def obtener_por_id(self, p_id):
        conn = self.db.get_connection()
        row = conn.execute("SELECT * FROM productos WHERE id = ?", (p_id,)).fetchone()
        conn.close()
        return self._mapear_producto(row) if row else None

    def actualizar_stock(self, p_id, cantidad):
        conn = self.db.get_connection()
        conn.execute("UPDATE productos SET stock = ? WHERE id = ?", (cantidad, p_id))
        conn.commit()
        conn.close()

    def obtener_analisis_rentabilidad(self):
        conn = self.db.get_connection()
        query = """
            SELECT p.nombre, 
                CAST(p.precio AS REAL) as precio, 
                CAST(p.costo AS REAL) as costo, 
                SUM(vd.cantidad) as vendidos,
                ((CAST(p.precio AS REAL) - CAST(p.costo AS REAL)) * SUM(vd.cantidad)) as utilidad
            FROM venta_detalle vd 
            JOIN productos p ON vd.producto_id = p.id
            GROUP BY p.id 
            ORDER BY utilidad DESC
        """
        rows = conn.execute(query).fetchall()
        conn.close()
        return rows

class VentaRepository:
    def __init__(self):
        self.db = Database

    def guardar(self, venta_obj, producto_id, cantidad):
        conn = self.db.get_connection()
        try:
            cur = conn.execute("""
                INSERT INTO ventas (fecha, metodo_pago, total, dni, cliente_nombre)
                VALUES (?, ?, ?, ?, ?)
            """, (venta_obj.fecha, venta_obj.metodo_pago, venta_obj.total, 
                  venta_obj.dni, venta_obj.cliente_nombre))
            
            v_id = cur.lastrowid
            # Guardar detalle
            conn.execute("""
                INSERT INTO venta_detalle (venta_id, producto_id, cantidad, precio_unit, subtotal)
                VALUES (?, ?, ?, ?, ?)
            """, (v_id, producto_id, cantidad, venta_obj.total/cantidad, venta_obj.total))
            
            conn.commit()
            return v_id
        except Exception as e:
            conn.rollback()
            return None
        finally:
            conn.close()

    def buscar_por_dni(self, dni):
        conn = self.db.get_connection()
        query = """
            SELECT v.id as id_venta, v.fecha, p.nombre as producto, vd.cantidad, v.metodo_pago, v.total
            FROM ventas v
            JOIN venta_detalle vd ON v.id = vd.venta_id
            JOIN productos p ON vd.producto_id = p.id
            WHERE v.dni = ? ORDER BY v.fecha DESC
        """
        rows = conn.execute(query, (dni,)).fetchall()
        conn.close()
        return rows

    def obtener_ranking_vip(self, limite=5):
        conn = self.db.get_connection()
        query = """
            SELECT cliente_nombre, dni, 
                SUM(total) as total_gastado, 
                COUNT(id) as n_compras
            FROM ventas 
            GROUP BY dni, cliente_nombre 
            ORDER BY total_gastado DESC 
            LIMIT ?
        """
        rows = conn.execute(query, (limite,)).fetchall()
        conn.close()
        return rows

# =========================================================================
# 3. CAPA DE SERVICIO (Lógica de Negocio)
# =========================================================================

class TiendaService:
    def __init__(self):
        self.prod_repo = ProductoRepository()
        self.venta_repo = VentaRepository()

    def realizar_venta(self, p_id, cant, dni, nombre, metodo, pagado):
        producto = self.prod_repo.obtener_por_id(p_id)
        if not producto or producto.stock < cant:
            return None, "Stock insuficiente o producto inexistente"

        total = producto.precio * cant
        total_con_igv = total * 1.18
        cambio = max(0, pagado - total_con_igv) if metodo == "Efectivo" else 0

        # Crear objeto Venta
        nueva_venta = Venta(None, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), 
                            metodo, total_con_igv, dni, nombre)
        
        id_v = self.venta_repo.guardar(nueva_venta, p_id, cant)
        if id_v:
            self.prod_repo.actualizar_stock(p_id, producto.stock - cant)
            return {"total": total_con_igv, "cambio": cambio}, None
        return None, "Error al guardar"

# =========================================================================
# 4. RUTAS (Controlador)
# =========================================================================

service = TiendaService()

@app.route("/")
def index():
    return render_template("index.html", productos=service.prod_repo.obtener_todos())

@app.route("/vender", methods=["POST"])
def vender():
    res, error = service.realizar_venta(
        int(request.form["producto_id"]), int(request.form["cantidad"]),
        request.form["dni"], request.form["nombre"],
        request.form["metodo_pago"], float(request.form.get("monto_pagado") or 0)
    )
    if error: return f"Error: {error} <a href='/'>Volver</a>"
    return render_template("index.html", productos=service.prod_repo.obtener_todos(), exito=True, res=res)

@app.route("/ranking")
def ranking():
    return render_template("ranking.html", ranking=service.venta_repo.obtener_ranking_vip())

@app.route("/rentabilidad")
def rentabilidad():
    return render_template("rentabilidad.html", lista=service.prod_repo.obtener_analisis_rentabilidad())

@app.route("/pasillos")
def pasillos():
    productos = service.prod_repo.obtener_todos()
    mapa = {}
    for p in productos:
        if p.pasillo not in mapa: mapa[p.pasillo] = []
        mapa[p.pasillo].append(p)
    return render_template("pasillos.html", pasillos=mapa)

@app.route("/alertas")
def alertas():
    prods = [p for p in service.prod_repo.obtener_todos() if p.tiene_stock_bajo()]
    return render_template("alertas.html", alertas=prods)

@app.route("/buscar", methods=["POST"])
def buscar():
    dni = request.form["dni"]
    # Asegúrate de que el repositorio devuelva 'total' y 'id_venta'
    ventas = service.venta_repo.buscar_por_dni(dni)
    return render_template("buscar.html", ventas=ventas, dni=dni)

@app.route("/descargar_boleta/<int:venta_id>")
def descargar_boleta(venta_id):
    conn = Database.get_connection()
    v = conn.execute("SELECT * FROM ventas WHERE id = ?", (venta_id,)).fetchone()
    detalles = conn.execute("""
        SELECT p.nombre, vd.cantidad, vd.precio_unit, vd.subtotal 
        FROM venta_detalle vd JOIN productos p ON vd.producto_id = p.id 
        WHERE vd.venta_id = ?""", (venta_id,)).fetchall()
    conn.close()

    if not v: return "Venta no encontrada", 404

    nombre_archivo = f"boleta_{v['cliente_nombre'].replace(' ', '_')}.txt"
    ruta_txt = os.path.join(BASE_DIR, nombre_archivo)
    
    # Cálculos para la boleta
    total = v['total']
    subtotal = total / 1.18
    igv = total - subtotal

    with open(ruta_txt, "w", encoding="utf-8") as f:
        # Encabezado estilo Ticket
        f.write("******************************************\n")
        f.write("         SGA: GESTION DE TIENDA         \n")
        f.write("      RUC: 20123456789 - LIMA, PERU      \n")
        f.write("******************************************\n\n")
        
        f.write(f" BOLETA ELECTRONICA:  EB01-{venta_id:06d}\n")
        f.write(f" FECHA: {v['fecha']}\n")
        f.write(f" CLIENTE: {v['cliente_nombre'].upper()}\n")
        f.write(f" DNI: {v['dni']}\n")
        f.write(f" PAGO: {v['metodo_pago'].upper()}\n")
        f.write("------------------------------------------\n")
        
        # Cabecera de tabla alineada
        # {:<18} significa 18 espacios alineado a la izquierda
        # {:>5} significa 5 espacios alineado a la derecha
        f.write(f"{'DESCRIPCION':<20} {'CANT':>5} {'TOTAL':>12}\n")
        f.write("------------------------------------------\n")
        
        for d in detalles:
            nombre_prod = d['nombre'][:19] # Cortamos el nombre si es muy largo
            f.write(f"{nombre_prod:<20} {d['cantidad']:>5} {d['subtotal']:>12.2f}\n")
        
        f.write("------------------------------------------\n")
        
        # Resumen de montos
        f.write(f"{'SUBTOTAL:':<28} S/ {subtotal:>8.2f}\n")
        f.write(f"{'IGV (18%):':<28} S/ {igv:>8.2f}\n")
        f.write(f"{'TOTAL A PAGAR:':<28} S/ {total:>8.2f}\n")
        f.write("------------------------------------------\n\n")
        
        f.write("******************************************\n")
        f.write("       GRACIAS POR SU PREFERENCIA!         \n")
        f.write("Conserve su boleta para posibles reclamos   \n")
        f.write("******************************************\n")

    return send_file(ruta_txt, as_attachment=True)

if __name__ == "__main__":
    app.run(debug=True)