def paginate(query, page: int, per_page: int):
    total = query.count()
    items = query.offset((page - 1) * per_page).limit(per_page).all()
    total_pages = max(1, (total + per_page - 1) // per_page)
    meta = {
        "page": page,
        "per_page": per_page,
        "total_items": total,
        "total_pages": total_pages,
    }
    return items, meta
