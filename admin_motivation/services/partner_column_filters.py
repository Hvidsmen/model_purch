"""Aggregate partner columns; filters run on complete groups before paging."""
COLUMNS=[('partner','Партнёр','text'),('count','Строк','number'),('shipments','Отгрузки, USD','money'),
         ('quarterly','Квартальная, USD','money'),('annual','Годовая, USD','money'),('possible','Всего мотивация, USD','money')]


def headers(query):
    return [dict(title=title,index=i,active='partner_col_'+str(i) in query,
                 direction=query.get('partner_col_dir','asc') if query.get('partner_col_sort')==str(i) else '')
            for i,(_,title,_) in enumerate(COLUMNS)]
