#!KAMAILIO
#
# SBC de la centralita: frontera SIP entre el troncal de Netelip y los FreeSWITCH internos.
#   Netelip  --(SIP, IP autorizada)-->  Kamailio  --(dispatcher)-->  FreeSWITCH (perfil external, :5080)
#   FreeSWITCH  -->  Kamailio  -->  Netelip            (llamadas salientes)
# El audio se ancla en rtpengine para que FreeSWITCH no tenga que estar expuesto a Internet.
#
# Las variables {{...}} las rellena entrypoint.sh a partir del entorno del contenedor.

####### Parámetros globales #########
debug=2
log_stderror=yes
memdbg=5
memlog=5
children=8
auto_aliases=no
server_header="Server: centralita-sbc"
user_agent_header="User-Agent: centralita-sbc"

listen=udp:0.0.0.0:5060 advertise {{PUBLIC_IP}}:5060
listen=tcp:0.0.0.0:5060 advertise {{PUBLIC_IP}}:5060
alias="{{PUBLIC_IP}}"

####### Módulos #########
loadmodule "tm.so"
loadmodule "sl.so"
loadmodule "rr.so"
loadmodule "pv.so"
loadmodule "maxfwd.so"
loadmodule "textops.so"
loadmodule "siputils.so"
loadmodule "xlog.so"
loadmodule "sanity.so"
loadmodule "ctl.so"
loadmodule "kex.so"
loadmodule "corex.so"
loadmodule "ipops.so"
loadmodule "dispatcher.so"
loadmodule "rtpengine.so"

modparam("tm", "fr_timer", 5000)
modparam("tm", "fr_inv_timer", 60000)
modparam("rr", "enable_full_lr", 1)
modparam("rr", "append_fromtag", 1)

# Grupo 1 = motores de voz FreeSWITCH. Ping OPTIONS para sacar del reparto a los que caen.
modparam("dispatcher", "list_file", "/etc/kamailio/dispatcher.list")
modparam("dispatcher", "ds_ping_interval", 10)
modparam("dispatcher", "ds_probing_mode", 1)
modparam("dispatcher", "ds_ping_from", "sip:sbc@{{PUBLIC_IP}}")

modparam("rtpengine", "rtpengine_sock", "udp:{{RTPENGINE_HOST}}:22222")

####### Enrutamiento #########
request_route {
	if (!mf_process_maxfwd_header("10")) {
		sl_send_reply("483", "Too Many Hops");
		exit;
	}
	if (!sanity_check("17895", "7")) {
		xlog("L_WARN", "Mensaje SIP mal formado desde $si\n");
		exit;
	}

	# Diálogos ya establecidos (BYE, re-INVITE, ACK...)
	if (has_totag()) {
		route(WITHINDLG);
		exit;
	}

	if (is_method("CANCEL")) {
		if (t_check_trans()) {
			route(MEDIA);
			t_relay();
		}
		exit;
	}
	if (is_method("ACK")) {
		if (t_check_trans()) {
			t_relay();
		}
		exit;
	}
	t_check_trans();

	# Keepalives
	if (is_method("OPTIONS") && uri == myself && $rU == $null) {
		sl_send_reply("200", "OK");
		exit;
	}

	remove_hf("Route");
	if (is_method("INVITE|SUBSCRIBE")) {
		record_route();
	}

	# Saliente: viene de uno de nuestros FreeSWITCH
	if (ds_is_from_list("1")) {
		route(TO_NETELIP);
	}

	# Entrante: viene del troncal de Netelip
	if (is_in_subnet("$si", "{{NETELIP_NETWORKS}}")) {
		route(TO_FREESWITCH);
	}

	xlog("L_NOTICE", "Rechazado $rm de origen no autorizado $si\n");
	sl_send_reply("403", "Forbidden");
	exit;
}

route[WITHINDLG] {
	if (loose_route()) {
		route(MEDIA);
		t_relay();
		exit;
	}
	if (is_method("ACK")) {
		if (t_check_trans()) {
			t_relay();
		}
		exit;
	}
	sl_send_reply("404", "Not here");
	exit;
}

route[TO_NETELIP] {
	if (!is_method("INVITE|ACK|BYE|CANCEL|OPTIONS|UPDATE|INFO")) {
		sl_send_reply("405", "Method Not Allowed");
		exit;
	}
	$ru = "sip:" + $rU + "@{{NETELIP_HOST}}";
	route(MEDIA);
	if (!t_relay()) {
		sl_reply_error();
	}
	exit;
}

route[TO_FREESWITCH] {
	if (!ds_select_dst("1", "4")) {
		xlog("L_ERR", "No hay FreeSWITCH disponibles para $ru\n");
		send_reply("503", "Service Unavailable");
		exit;
	}
	t_on_failure("FS_FAILOVER");
	route(MEDIA);
	if (!t_relay()) {
		sl_reply_error();
	}
	exit;
}

# Ancla el audio en rtpengine en INVITE/UPDATE con SDP y lo libera en BYE/CANCEL.
route[MEDIA] {
	if (is_method("INVITE|UPDATE|ACK") && has_body("application/sdp")) {
		rtpengine_manage("replace-origin replace-session-connection");
	} else if (is_method("BYE|CANCEL")) {
		rtpengine_delete();
	}
	t_on_reply("MEDIA_REPLY");
}

onreply_route[MEDIA_REPLY] {
	if (has_body("application/sdp")) {
		rtpengine_manage("replace-origin replace-session-connection");
	}
}

# Si un FreeSWITCH falla o no responde, se prueba con el siguiente.
failure_route[FS_FAILOVER] {
	if (t_is_canceled()) {
		exit;
	}
	if (t_check_status("5[0-9][0-9]") || (t_branch_timeout() && !t_branch_replied())) {
		ds_mark_dst("ip");
		if (ds_next_dst()) {
			t_on_failure("FS_FAILOVER");
			route(MEDIA);
			t_relay();
			exit;
		}
	}
}
